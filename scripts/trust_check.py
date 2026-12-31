"""Run by smoke_test.py: an HTTPS server signed by a root that only this computer trusts (the
way an antivirus or an office network re-signs sites) must be accepted, and certifi's list kept.
Prints one JSON line. Reaches nothing but localhost."""
import datetime, http.server, json, os, ssl, sys, tempfile, threading, urllib.request
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
import ipaddress
d = tempfile.mkdtemp()
now = datetime.datetime.now(datetime.timezone.utc)
def cert(cn, key, issuer_cn, issuer_key, ca):
    b = (x509.CertificateBuilder().subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)]))
         .issuer_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, issuer_cn)])).public_key(key.public_key())
         .serial_number(x509.random_serial_number()).not_valid_before(now - datetime.timedelta(days=1)).not_valid_after(now + datetime.timedelta(days=2))
         .add_extension(x509.BasicConstraints(ca=ca, path_length=None), critical=True))
    if ca:
        b = b.add_extension(x509.KeyUsage(digital_signature=True, key_cert_sign=True, crl_sign=True, content_commitment=False, key_encipherment=False, data_encipherment=False, key_agreement=False, encipher_only=False, decipher_only=False), critical=True)
    else:
        b = b.add_extension(x509.SubjectAlternativeName([x509.DNSName("localhost"), x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]), critical=False)
        b = b.add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(issuer_key.public_key()), critical=False)
    if ca:
        b = b.add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
    return b.sign(issuer_key, hashes.SHA256())
ck, sk = ec.generate_private_key(ec.SECP256R1()), ec.generate_private_key(ec.SECP256R1())
ca, leaf = cert("office inspection root", ck, "office inspection root", ck, True), cert("localhost", sk, "office inspection root", ck, False)
P = serialization.Encoding.PEM
open(os.path.join(d, "ca.pem"), "wb").write(ca.public_bytes(P))
open(os.path.join(d, "leaf.pem"), "wb").write(leaf.public_bytes(P) + sk.private_bytes(P, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200); self.end_headers(); self.wfile.write(b"ok")
    def log_message(self, *a): pass
srv = http.server.HTTPServer(("127.0.0.1", 0), H)
sc = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER); sc.load_cert_chain(os.path.join(d, "leaf.pem"))
srv.socket = sc.wrap_socket(srv.socket, server_side=True)
threading.Thread(target=srv.serve_forever, daemon=True).start()
url = "https://localhost:%d/" % srv.server_address[1]
def get(ctx):
    try:
        return urllib.request.urlopen(url, timeout=10, context=ctx).read().decode()
    except Exception as exc:
        return "refused" if "CERTIFICATE_VERIFY_FAILED" in str(exc) else "error: %s" % exc
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from kcoder import trust
import certifi
plain = get(trust.build())                                   # the root is nowhere yet: refused
old = get(ssl.create_default_context(cafile=certifi.where()))  # what kcoder did before: certifi alone
os.environ["SSL_CERT_FILE"] = os.path.join(d, "ca.pem")      # the root is now in the system's list
both = trust.build()
print(json.dumps([plain, old, get(both), both.cert_store_stats()["x509_ca"] > 100, trust.is_cert_error("x CERTIFICATE_VERIFY_FAILED y")]))
