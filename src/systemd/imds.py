# SPDX-License-Identifier: LGPL-2.1-or-later

"""Client for systemd-imdsd, systemd's cloud Instance Metadata Service daemon.

The daemon is reached over its Varlink socket. A :class:`SystemdIMDSClient`
keeps one connection open, so that many lookups share it instead of starting
the systemd-imds tool once per key.

>>> from systemd import imds
>>> with imds.SystemdIMDSClient() as client:          # doctest: +SKIP
...     client.get(well_known='hostname')
b'myhost'
"""

import base64 as _base64
import json as _json
import re as _re
import socket as _socket

ADDRESS = '/run/systemd/io.systemd.InstanceMetadata'
INTERFACE = 'io.systemd.InstanceMetadata'

# systemd-imdsd gives up on a request by itself after 40s (45s when it has to
# try several network interfaces), so wait a little longer than that.
DEFAULT_TIMEOUT = 50


class SystemdIMDSError(Exception):
    """An error reply from systemd-imdsd.

    :attr:`error` holds the Varlink error name, for example
    ``io.systemd.InstanceMetadata.Timeout``.
    """

    def __init__(self, error, parameters=None):
        super().__init__(error)
        self.error = error
        self.parameters = parameters or {}


class SystemdIMDSKeyNotFound(SystemdIMDSError):
    """The metadata service does not have the requested key."""


class SystemdIMDSNotAvailable(SystemdIMDSError):
    """The metadata service refused the request or is turned off.

    systemd-imdsd reports this when IMDS answers HTTP 403. Retrying does not
    help.
    """


_ERRORS = {
    f'{INTERFACE}.KeyNotFound': SystemdIMDSKeyNotFound,
    f'{INTERFACE}.WellKnownKeyUnset': SystemdIMDSKeyNotFound,
    f'{INTERFACE}.NotAvailable': SystemdIMDSNotAvailable,
}


def key_from_url(url):
    """Return the systemd-imdsd key for a metadata URL.

    Takes a URL of the form ``http://ADDRESS/VERSION/meta-data/...`` (or
    ``user-data``, ``dynamic``), as built by programs that talk to the metadata
    service directly, and drops the address and the API version segment, as
    systemd-imdsd uses its own:

    >>> key_from_url('http://169.254.169.254/latest/meta-data/hostname')
    '/meta-data/hostname'
    >>> key_from_url('http://169.254.169.254/2009-04-04/user-data')
    '/user-data'

    Returns None if the URL has no ``meta-data``, ``user-data`` or
    ``dynamic`` part.
    """
    m = _re.search(r'/[^/]+(/(?:meta-data|user-data|dynamic).*)', url)
    if m:
        return m.group(1).rstrip('/') or '/'
    return None


class SystemdIMDSClient(object):
    """A connection to systemd-imdsd.

    Requests on one connection are answered in order, one at a time. If the
    connection breaks (for example because the daemon was restarted), the
    next request reconnects once and is sent again.
    """

    def __init__(self, address=ADDRESS, timeout=DEFAULT_TIMEOUT):
        self.address = address
        self.timeout = timeout
        self._sock = None
        self._buf = bytearray()
        self._connect()

    def _connect(self):
        sock = _socket.socket(_socket.AF_UNIX, _socket.SOCK_STREAM)
        sock.settimeout(self.timeout)
        try:
            sock.connect(self.address)
        except OSError:
            sock.close()
            raise
        self._sock = sock
        self._buf = bytearray()

    def close(self):
        """Close the connection. Further requests open a new one."""
        if self._sock is not None:
            self._sock.close()
            self._sock = None

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()

    def _exchange(self, message):
        if self._sock is None:
            self._connect()
        # Varlink: one JSON object per message, terminated by a NUL byte
        self._sock.sendall(message)
        while True:
            end = self._buf.find(b'\0')
            if end >= 0:
                break
            chunk = self._sock.recv(65536)
            if not chunk:
                raise ConnectionResetError('systemd-imdsd closed the connection')
            self._buf += chunk
        reply = bytes(self._buf[:end])
        del self._buf[:end + 1]
        return _json.loads(reply.decode('utf-8'))

    def call(self, method, parameters=None):
        """Call a Varlink method of systemd-imdsd and return its reply parameters.

        Raises :class:`SystemdIMDSError` (or a subclass) for an error reply, and
        :class:`OSError` if the daemon cannot be reached.
        """
        message = _json.dumps({'method': method,
                               'parameters': parameters or {}}).encode('utf-8') + b'\0'
        try:
            reply = self._exchange(message)
        except (ConnectionError, BrokenPipeError):
            # The daemon may have been restarted. Try once more on a new connection.
            self.close()
            reply = self._exchange(message)
        except Exception:
            # A timeout or garbled reply leaves the connection in an unknown state.
            self.close()
            raise

        if 'error' in reply:
            error = reply['error']
            raise _ERRORS.get(error, SystemdIMDSError)(error, reply.get('parameters'))
        return reply.get('parameters', {})

    def get(self, key=None, well_known=None, refresh=None, cache=None):
        """Return the value of an IMDS key as bytes.

        :param key: the key, a path below the metadata service's base URL
        :param well_known: a well-known key instead of (or as base for) ``key``,
            for example ``'hostname'`` or ``'ssh_key'``
        :param refresh: the oldest cached answer to accept, in seconds
        :param cache: ``False`` to bypass the daemon's cache
        :raises SystemdIMDSKeyNotFound: if the metadata service does not have the key
        """
        parameters = {}
        if key is not None:
            parameters['key'] = key
        if well_known is not None:
            parameters['wellKnown'] = well_known
        if refresh is not None:
            parameters['refreshUSec'] = int(refresh * 1000000)
        if cache is not None:
            parameters['cache'] = bool(cache)

        reply = self.call(f'{INTERFACE}.Get', parameters)
        return _base64.b64decode(reply.get('data', ''))


def get(key=None, **kwargs):
    """Look up one key over a new connection. See :meth:`SystemdIMDSClient.get`."""
    with SystemdIMDSClient() as client:
        return client.get(key, **kwargs)
