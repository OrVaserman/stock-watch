"""Web push to the phone, with no server and no new secret.

The site subscribes the phone's browser (on iPhone: the site added to the home screen) and the owner sends
the subscription to the Telegram bot as "/push <code>". Each run then encrypts every alert for that phone
(RFC 8291) and hands it to the phone's push service, signed with a VAPID key (RFC 8292).

The VAPID key is derived from TELEGRAM_TOKEN, so nothing new has to be kept secret. If the bot token is ever
replaced, the key changes and the phone has to be subscribed again from the site."""
import base64
import hashlib
import hmac
import json
import os
import struct
import time
from urllib.parse import urlsplit

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

CURVE_N = 0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551
RECORD = 4096


def b64u(b):
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def unb64u(s):
    s = s.strip()
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def vapid_key(token):
    """A fixed P-256 key derived from the bot token: the same key on every run."""
    d = int.from_bytes(hmac.new(token.encode(), b"stock-watch web push vapid v1", hashlib.sha256).digest(), "big")
    return ec.derive_private_key(d % (CURVE_N - 1) + 1, ec.SECP256R1())


def raw_public(key):
    return key.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)


def public_key(token):
    """The key the site passes to pushManager.subscribe, base64url."""
    return b64u(raw_public(vapid_key(token)))


def _hmac(key, data):
    return hmac.new(key, data, hashlib.sha256).digest()


def encrypt(p256dh, auth, payload, salt=None, server_key=None):
    """aes128gcm body for one push message (RFC 8291). salt and server_key are only fixed in tests."""
    ua_public = unb64u(p256dh)
    secret = unb64u(auth)
    salt = salt or os.urandom(16)
    server_key = server_key or ec.generate_private_key(ec.SECP256R1())
    as_public = raw_public(server_key)
    peer = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), ua_public)
    shared = server_key.exchange(ec.ECDH(), peer)
    ikm = _hmac(_hmac(secret, shared), b"WebPush: info\x00" + ua_public + as_public + b"\x01")
    prk = _hmac(salt, ikm)
    cek = _hmac(prk, b"Content-Encoding: aes128gcm\x00\x01")[:16]
    nonce = _hmac(prk, b"Content-Encoding: nonce\x00\x01")[:12]
    data = payload if isinstance(payload, bytes) else payload.encode()
    body = AESGCM(cek).encrypt(nonce, data + b"\x02", None)
    return salt + struct.pack(">IB", RECORD, len(as_public)) + as_public + body


def vapid_header(endpoint, key, contact, now=None):
    """The Authorization header that proves the message comes from the key the phone subscribed with."""
    u = urlsplit(endpoint)
    claims = {"aud": f"{u.scheme}://{u.netloc}", "exp": int(now or time.time()) + 12 * 3600, "sub": contact}
    head = b64u(json.dumps({"typ": "JWT", "alg": "ES256"}, separators=(",", ":")).encode())
    body = b64u(json.dumps(claims, separators=(",", ":")).encode())
    der = key.sign(f"{head}.{body}".encode(), ec.ECDSA(hashes.SHA256()))
    r, s = decode_dss_signature(der)
    sig = b64u(r.to_bytes(32, "big") + s.to_bytes(32, "big"))
    return f"vapid t={head}.{body}.{sig}, k={b64u(raw_public(key))}"


def parse_code(code):
    """The site's code: base64url of {"e": endpoint, "p": p256dh, "a": auth}. None if it is not one."""
    try:
        d = json.loads(unb64u(code).decode())
        sub = {"endpoint": str(d["e"]), "p256dh": str(d["p"]), "auth": str(d["a"])}
    except Exception:
        return None
    if not sub["endpoint"].startswith("https://") or len(unb64u(sub["p256dh"])) != 65 or len(unb64u(sub["auth"])) != 16:
        return None
    return sub


def send(post, sub, message, token, contact):
    """Deliver one message. Returns the push service's HTTP status (201 is delivered; 404/410 means gone)."""
    key = vapid_key(token)
    body = encrypt(sub["p256dh"], sub["auth"], json.dumps(message, ensure_ascii=False))
    r = post(sub["endpoint"], data=body, timeout=20, headers={
        "Authorization": vapid_header(sub["endpoint"], key, contact),
        "Content-Encoding": "aes128gcm", "Content-Type": "application/octet-stream",
        "TTL": "43200", "Urgency": "high"})
    return r.status_code
