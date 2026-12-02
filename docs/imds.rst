.. SPDX-License-Identifier: LGPL-2.1-or-later

`systemd.imds` module
=====================

.. automodule:: systemd.imds

systemd-imdsd (systemd 261 and newer) reads the cloud's Instance Metadata
Service (IMDS) on behalf of other programs, and serves it on the Varlink socket
``/run/systemd/io.systemd.InstanceMetadata``. It takes care of the details of
the cloud in use, such as acquiring tokens, retries and caching. This module
talks to that socket directly and needs nothing beyond the Python standard
library.

Keys are paths below the metadata service's base URL. Well-known keys, such as
``hostname``, ``region``, ``zone`` or ``ssh_key``, are mapped to the right path
for the detected cloud by systemd-imdsd.

Example::

    from systemd import imds

    with imds.SystemdIMDSClient() as client:
        hostname = client.get(well_known='hostname')
        try:
            ssh_key = client.get(well_known='ssh_key')
        except imds.SystemdIMDSKeyNotFound:
            ssh_key = None

All lookups made through one :class:`SystemdIMDSClient` share its connection.
For a single lookup, :func:`get` opens and closes a connection itself.

`SystemdIMDSClient` class
-------------------------

.. autoclass:: SystemdIMDSClient
   :members: get, call, close

.. autofunction:: get

.. autofunction:: key_from_url

Exceptions
----------

.. autoexception:: SystemdIMDSError

.. autoexception:: SystemdIMDSKeyNotFound

   Raised for ``io.systemd.InstanceMetadata.KeyNotFound`` and
   ``io.systemd.InstanceMetadata.WellKnownKeyUnset``.

.. autoexception:: SystemdIMDSNotAvailable

   Raised for ``io.systemd.InstanceMetadata.NotAvailable``.

Any other error reply raises :class:`SystemdIMDSError`, with the Varlink error
name in its ``error`` attribute. If systemd-imdsd cannot be reached,
:class:`OSError` is raised.

Constants
---------

.. autodata:: ADDRESS

.. autodata:: INTERFACE

.. autodata:: DEFAULT_TIMEOUT
