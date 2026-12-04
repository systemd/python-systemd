# SPDX-License-Identifier: LGPL-2.1-or-later

import base64
import json
import os
import socket
import tempfile
import threading

import pytest

from systemd import imds


class FakeDaemon(object):
    """A stand-in for systemd-imdsd on a temporary socket.

    handler(method, parameters) returns the reply dict for each call. If it
    returns None, the connection is closed without a reply.
    """

    def __init__(self, handler):
        self.dir = tempfile.mkdtemp()
        self.path = os.path.join(self.dir, 'imds.sock')
        self.handler = handler
        self.calls = []
        self.connections = 0
        self.server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.server.bind(self.path)
        self.server.listen(4)
        self.thread = threading.Thread(target=self._serve)
        self.thread.daemon = True
        self.thread.start()

    def _serve(self):
        while True:
            try:
                conn, _ = self.server.accept()
            except OSError:
                return
            self.connections += 1
            with conn:
                buf = b''
                while True:
                    while b'\0' not in buf and (chunk := conn.recv(4096)):
                        buf += chunk
                    if b'\0' not in buf:
                        break
                    msg, _, buf = buf.partition(b'\0')
                    request = json.loads(msg.decode())
                    self.calls.append(request)
                    if (reply := self.handler(request['method'], request.get('parameters', {}))) is None:
                        break
                    conn.sendall(json.dumps(reply).encode() + b'\0')

    def close(self):
        self.server.close()
        os.unlink(self.path)
        os.rmdir(self.dir)


def data(value):
    return {'parameters': {'data': base64.b64encode(value).decode()}}


@pytest.fixture
def daemon(request):
    values = {
        '/hostname': b'myhost',
        '/region': b'region-1',
    }

    def handler(method, parameters):
        assert method == 'io.systemd.InstanceMetadata.Get'
        key = parameters.get('key')
        if key in values:
            return data(values[key])
        return {'error': 'io.systemd.InstanceMetadata.KeyNotFound'}

    d = FakeDaemon(handler)
    request.addfinalizer(d.close)
    return d


def test_get_over_one_connection(daemon):
    with imds.SystemdIMDSClient(daemon.path) as client:
        assert client.get('/hostname') == b'myhost'
        assert client.get('/region') == b'region-1'
    assert daemon.connections == 1
    assert [c['parameters']['key'] for c in daemon.calls] == [
        '/hostname', '/region']


def test_key_not_found(daemon):
    with imds.SystemdIMDSClient(daemon.path) as client:
        with pytest.raises(imds.SystemdIMDSKeyNotFound) as e:
            client.get('/does-not-exist')
        assert e.value.error == 'io.systemd.InstanceMetadata.KeyNotFound'
        # the connection is still usable afterwards
        assert client.get('/hostname') == b'myhost'
    assert daemon.connections == 1


def test_parameters(daemon):
    with imds.SystemdIMDSClient(daemon.path) as client:
        with pytest.raises(imds.SystemdIMDSKeyNotFound):
            client.get(well_known='hostname', refresh=1.5, cache=False)
    assert daemon.calls[0]['parameters'] == {
        'wellKnown': 'hostname', 'refreshUSec': 1500000, 'cache': False}


def test_other_error():
    d = FakeDaemon(lambda m, p: {'error': 'io.systemd.InstanceMetadata.Timeout'})
    try:
        with imds.SystemdIMDSClient(d.path) as client:
            with pytest.raises(imds.SystemdIMDSError) as e:
                client.get('/hostname')
            assert not isinstance(e.value, imds.SystemdIMDSKeyNotFound)
            assert e.value.error == 'io.systemd.InstanceMetadata.Timeout'
    finally:
        d.close()


def test_not_available():
    d = FakeDaemon(lambda m, p: {'error': 'io.systemd.InstanceMetadata.NotAvailable'})
    try:
        with imds.SystemdIMDSClient(d.path) as client:
            with pytest.raises(imds.SystemdIMDSNotAvailable) as e:
                client.get('/hostname')
            assert e.value.error == 'io.systemd.InstanceMetadata.NotAvailable'
            # an error reply leaves the connection usable
            with pytest.raises(imds.SystemdIMDSNotAvailable):
                client.get('/hostname')
        assert d.connections == 1
    finally:
        d.close()


def test_reconnect_once():
    state = {'n': 0}

    def handler(method, parameters):
        state['n'] += 1
        if state['n'] == 2:
            return None   # drop the connection, as a restarted daemon would
        return data(b'ok')

    d = FakeDaemon(handler)
    try:
        with imds.SystemdIMDSClient(d.path) as client:
            assert client.get('/a') == b'ok'
            assert client.get('/b') == b'ok'   # sent again on a new connection
        assert d.connections == 2
    finally:
        d.close()


def test_no_daemon():
    with pytest.raises(OSError):
        imds.SystemdIMDSClient('/nonexistent/io.systemd.InstanceMetadata')


@pytest.mark.parametrize('url,key', [
    ('http://169.254.169.254/latest/meta-data/hostname', '/meta-data/hostname'),
    ('http://169.254.169.254/2009-04-04/meta-data/', '/meta-data'),
    ('http://169.254.169.254/latest/user-data', '/user-data'),
    ('http://[2001:db8::1]/latest/dynamic/instance-identity/document',
     '/dynamic/instance-identity/document'),
    ('http://169.254.169.254/latest/api/token', None),
])
def test_key_from_url(url, key):
    assert imds.key_from_url(url) == key
