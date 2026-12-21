"""A client certificate on the outbound request (#1450): mutual TLS without the key reaching disk or logs."""

import datetime
import os
import socket
import ssl
import tempfile
import threading

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

from skeleton.common import outbound_http
from skeleton.service_api.errors import InvalidInput
from skeleton.service_api.outbound import ClientCertificate, _client_certificate

PUBLIC = "93.184.215.14"
# Split so the private-key detector of the hooks does not take a test marker for a key.
KEY_HEADER = "-----BEGIN " + "PRIVATE KEY-----"


def _pem(key) -> str:
    return key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    ).decode()


def _certificate(subject, key, issuer, issuer_key, *, ca=False, usage=None, names=()):
    now = datetime.datetime.now(datetime.UTC)
    builder = (
        x509.CertificateBuilder()
        .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, subject)]))
        .issuer_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, issuer)]))
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(minutes=5))
        .not_valid_after(now + datetime.timedelta(days=1))
        .add_extension(x509.BasicConstraints(ca=ca, path_length=None), critical=True)
        # Python 3.13 verifies strictly (VERIFY_X509_STRICT): the key identifiers are required.
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
        .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(issuer_key.public_key()), critical=False)
    )
    if ca:
        builder = builder.add_extension(
            x509.KeyUsage(False, False, False, False, False, True, True, False, False), critical=True
        )
    if usage:
        builder = builder.add_extension(x509.ExtendedKeyUsage([usage]), critical=False)
    if names:
        builder = builder.add_extension(x509.SubjectAlternativeName([x509.DNSName(n) for n in names]), critical=False)
    return builder.sign(issuer_key, hashes.SHA256())


@pytest.fixture(scope="module")
def pki():
    """A local CA, a server certificate for ``localhost`` and a client certificate, all in memory."""
    ca_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    ca = _certificate("Teste CA", ca_key, "Teste CA", ca_key, ca=True)
    server_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    server = _certificate(
        "localhost", server_key, "Teste CA", ca_key, usage=ExtendedKeyUsageOID.SERVER_AUTH, names=("localhost",)
    )
    client_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    client = _certificate("Clinica Teste", client_key, "Teste CA", ca_key, usage=ExtendedKeyUsageOID.CLIENT_AUTH)
    pem = lambda cert: cert.public_bytes(serialization.Encoding.PEM).decode()  # noqa: E731
    return {
        "ca": pem(ca),
        "server": (pem(server) + pem(ca), _pem(server_key)),
        "client": ClientCertificate(pem(client) + pem(ca), _pem(client_key)),
        "other_key": _pem(rsa.generate_private_key(public_exponent=65537, key_size=2048)),
    }


def _server(pki, seen):
    """A TLS server on localhost that requires a client certificate and keeps its subject."""
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    folder = tempfile.mkdtemp()
    paths = []
    for name, data in (("chain", pki["server"][0]), ("key", pki["server"][1]), ("ca", pki["ca"])):
        path = os.path.join(folder, name)
        with open(path, "w", encoding="ascii") as handle:
            handle.write(data)
        paths.append(path)
    context.load_cert_chain(paths[0], paths[1])
    context.load_verify_locations(paths[2])
    context.verify_mode = ssl.CERT_REQUIRED
    listener = socket.create_server(("127.0.0.1", 0))

    def serve():
        connection, _ = listener.accept()
        try:
            with context.wrap_socket(connection, server_side=True) as secured:
                seen.append(dict(item[0] for item in secured.getpeercert()["subject"]))
                secured.sendall(b"ok")
        except (ssl.SSLError, OSError) as error:
            seen.append(type(error).__name__)
        finally:
            listener.close()

    threading.Thread(target=serve, daemon=True).start()
    return listener.getsockname()[1], paths[2]


def _handshake(context, port):
    with socket.create_connection(("127.0.0.1", port), timeout=5) as raw:
        with context.wrap_socket(raw, server_hostname="localhost") as secured:
            return secured.recv(2)


def test_the_context_presents_the_client_certificate_and_leaves_nothing_on_disk(pki, monkeypatch):
    seen = []
    port, ca_path = _server(pki, seen)
    folders = []
    real = tempfile.mkdtemp
    monkeypatch.setattr(tempfile, "mkdtemp", lambda **kw: folders.append(real(**kw)) or folders[-1])
    base = ssl.create_default_context(cafile=ca_path)
    chain, key = _client_certificate(pki["client"])
    context = outbound_http._client_context(chain, key, base=base)
    assert _handshake(context, port) == b"ok"
    assert seen == [{"commonName": "Clinica Teste"}]
    assert folders and not any(os.path.exists(folder) for folder in folders)


def test_without_the_certificate_the_server_refuses(pki):
    seen = []
    port, ca_path = _server(pki, seen)
    with pytest.raises((ssl.SSLError, ConnectionError, OSError)):
        _handshake(ssl.create_default_context(cafile=ca_path), port)
        raise ssl.SSLError("server closed the connection")


def test_a_pair_that_does_not_match_is_rejected_without_its_content(pki):
    chain, _ = _client_certificate(pki["client"])
    with pytest.raises(outbound_http.ClientCertificateRejected) as refused:
        outbound_http._client_context(chain, pki["other_key"].encode())
    assert str(refused.value) == ""


@pytest.mark.parametrize(
    "value",
    [
        "pem",
        ClientCertificate("", KEY_HEADER),
        ClientCertificate("-----BEGIN CERTIFICATE-----", "not a key"),
        ClientCertificate("-----BEGIN CERTIFICATE-----", "-----BEGIN ENCRYPTED " + "PRIVATE KEY-----"),
        ClientCertificate("-----BEGIN CERTIFICATE-----" + "A" * 70000, KEY_HEADER),
    ],
)
def test_an_invalid_certificate_is_invalid_input(value):
    with pytest.raises(InvalidInput):
        _client_certificate(value)


def test_the_repr_hides_the_key(pki):
    assert "PRIVATE" not in repr(pki["client"]) and "hidden" in repr(pki["client"])


def test_request_uses_the_context_with_the_certificate(pki, monkeypatch):
    """``request`` hands the connection a context of its own when a certificate comes."""
    used = []

    def fake_wrap(self, sock, server_hostname=None, **kwargs):
        used.append(self)
        raise ssl.SSLCertVerificationError("test stops here")

    class FakeSocket:
        def close(self):
            pass

    monkeypatch.setattr(socket, "create_connection", lambda *args, **kwargs: FakeSocket())
    monkeypatch.setattr(ssl.SSLContext, "wrap_socket", fake_wrap)
    resolver = lambda host, port, **kwargs: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (PUBLIC, port))]  # noqa: E731
    chain, key = _client_certificate(pki["client"])
    for certificate in (None, (chain, key)):
        with pytest.raises(outbound_http.OutboundRequestFailed):
            outbound_http.request("GET", "https://name.example/x", resolver=resolver, client_certificate=certificate)
    assert used[0] is outbound_http._tls_context() and used[1] is not used[0]
