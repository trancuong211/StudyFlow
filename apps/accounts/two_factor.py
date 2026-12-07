import base64
import hashlib
import hmac
import secrets
import struct
import time
from urllib.parse import quote, urlencode


def generate_secret():
    return base64.b32encode(secrets.token_bytes(20)).decode().rstrip('=')


def _decode_secret(secret):
    normalized = secret.strip().upper().replace(' ', '')
    padding = '=' * ((8 - len(normalized) % 8) % 8)
    return base64.b32decode(normalized + padding)


def totp_code(secret, timestamp=None, step=30, digits=6):
    key = _decode_secret(secret)
    timestamp = time.time() if timestamp is None else timestamp
    counter = int(timestamp // step)
    digest = hmac.new(key, struct.pack('>Q', counter), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    binary = struct.unpack('>I', digest[offset:offset + 4])[0] & 0x7FFFFFFF
    return str(binary % (10 ** digits)).zfill(digits)


def verify(secret, code, window=1, step=30):
    if not secret or not code:
        return False
    now = time.time()
    for offset in range(-window, window + 1):
        candidate = totp_code(secret, now + offset * step)
        if hmac.compare_digest(candidate, str(code)):
            return True
    return False


def provisioning_uri(secret, account_name, issuer='StudyFlow'):
    label = quote(f'{issuer}:{account_name}')
    params = urlencode({
        'secret': secret,
        'issuer': issuer,
        'algorithm': 'SHA1',
        'digits': 6,
        'period': 30,
    })
    return f'otpauth://totp/{label}?{params}'
