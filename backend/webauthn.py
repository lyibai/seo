"""WebAuthn / Passkey verification (stdlib only).

Implements the subset needed for a self-hosted single-admin console:

* CBOR decoding of ``attestationObject`` / COSE public keys
* registration verification (attestation statement is intentionally not
  trusted — ``fmt=none`` semantics, which is the common approach for
  first-party passkeys)
* assertion verification for ES256 (P-256 ECDSA) and RS256 (RSA PKCS#1 v1.5)
* short-lived, single-use challenge store

Unsupported algorithms (EdDSA / PS256 / ES384 ...) are rejected explicitly so
the UI can tell the user to pick a different authenticator.
"""
import base64
import hashlib
import hmac
import json
import secrets
import struct
import threading
import time

CHALLENGE_TTL = 300
SUPPORTED_ALGS = {-7: "ES256", -257: "RS256"}

# NIST P-256 curve parameters
P256_P = 0xFFFFFFFF00000001000000000000000000000000FFFFFFFFFFFFFFFFFFFFFFFF
P256_A = P256_P - 3
P256_B = 0x5AC635D8AA3A93E7B3EBBD55769886BC651D06B0CC53B0F63BCE3C3E27D2604B
P256_N = 0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551
P256_G = (
    0x6B17D1F2E12C4247F8BCE6E563A440F277037D812DEB33A0F4A13945D898C296,
    0x4FE342E2FE1A7F9B8EE7EB4A7C0F9E162BCE33576B315ECECBB6406837BF51F5,
)

SHA256_DIGEST_INFO = bytes.fromhex("3031300d060960864801650304020105000420")


def b64u_encode(raw):
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def b64u_decode(text):
    if not isinstance(text, str):
        raise ValueError("base64url string expected")
    s = text.strip().replace("-", "+").replace("_", "/")
    s += "=" * (-len(s) % 4)
    try:
        return base64.b64decode(s, validate=True)
    except Exception:
        raise ValueError("invalid base64url")


# --------------------------------------------------------------------------- minimal CBOR

def _cbor_head(data, idx):
    if idx >= len(data):
        raise ValueError("cbor: truncated")
    ib = data[idx]
    idx += 1
    major, add = ib >> 5, ib & 0x1F
    if add < 24:
        return major, add, idx
    if add == 24:
        if idx + 1 > len(data):
            raise ValueError("cbor: truncated")
        return major, data[idx], idx + 1
    if add == 25:
        if idx + 2 > len(data):
            raise ValueError("cbor: truncated")
        return major, struct.unpack(">H", data[idx:idx + 2])[0], idx + 2
    if add == 26:
        if idx + 4 > len(data):
            raise ValueError("cbor: truncated")
        return major, struct.unpack(">I", data[idx:idx + 4])[0], idx + 4
    if add == 27:
        if idx + 8 > len(data):
            raise ValueError("cbor: truncated")
        return major, struct.unpack(">Q", data[idx:idx + 8])[0], idx + 8
    if add == 31:
        return major, None, idx  # indefinite length
    raise ValueError("cbor: unsupported additional info")


def _cbor_decode(data, idx=0, depth=0):
    if depth > 16:
        raise ValueError("cbor: nested too deep")
    major, val, idx = _cbor_head(data, idx)
    if val is None:
        # indefinite length containers / strings
        if major == 4:
            items = []
            while True:
                if idx >= len(data):
                    raise ValueError("cbor: truncated")
                if data[idx] == 0xFF:
                    return items, idx + 1
                item, idx = _cbor_decode(data, idx, depth + 1)
                items.append(item)
        if major == 5:
            out = {}
            while True:
                if idx >= len(data):
                    raise ValueError("cbor: truncated")
                if data[idx] == 0xFF:
                    return out, idx + 1
                k, idx = _cbor_decode(data, idx, depth + 1)
                v, idx = _cbor_decode(data, idx, depth + 1)
                out[k] = v
        if major == 2:
            chunks = []
            while True:
                if idx >= len(data):
                    raise ValueError("cbor: truncated")
                if data[idx] == 0xFF:
                    return b"".join(chunks), idx + 1
                chunk, idx = _cbor_decode(data, idx, depth + 1)
                if not isinstance(chunk, bytes):
                    raise ValueError("cbor: bad byte string chunk")
                chunks.append(chunk)
        if major == 3:
            chunks = []
            while True:
                if idx >= len(data):
                    raise ValueError("cbor: truncated")
                if data[idx] == 0xFF:
                    return "".join(chunks), idx + 1
                chunk, idx = _cbor_decode(data, idx, depth + 1)
                if not isinstance(chunk, str):
                    raise ValueError("cbor: bad text chunk")
                chunks.append(chunk)
        raise ValueError("cbor: unexpected indefinite item")
    if major == 0:
        return val, idx
    if major == 1:
        return -1 - val, idx
    if major == 2:
        if idx + val > len(data):
            raise ValueError("cbor: truncated bytes")
        return bytes(data[idx:idx + val]), idx + val
    if major == 3:
        if idx + val > len(data):
            raise ValueError("cbor: truncated text")
        try:
            return data[idx:idx + val].decode("utf-8"), idx + val
        except UnicodeDecodeError:
            raise ValueError("cbor: invalid utf-8")
    if major == 4:
        out = []
        for _ in range(val):
            item, idx = _cbor_decode(data, idx, depth + 1)
            out.append(item)
        return out, idx
    if major == 5:
        out = {}
        for _ in range(val):
            k, idx = _cbor_decode(data, idx, depth + 1)
            v, idx = _cbor_decode(data, idx, depth + 1)
            out[k] = v
        return out, idx
    if major == 6:
        return _cbor_decode(data, idx, depth + 1)
    if major == 7:
        if val == 20:
            return False, idx
        if val == 21:
            return True, idx
        if val == 22:
            return None, idx
        if val == 23:
            return None, idx
        return val, idx
    raise ValueError("cbor: unsupported major type")


def cbor_decode(data):
    value, end = _cbor_decode(data, 0)
    return value


# --------------------------------------------------------------------------- ECDSA / RSA

def _p256_is_on_curve(x, y):
    if not (0 <= x < P256_P and 0 <= y < P256_P):
        return False
    return (y * y - (x * x * x + P256_A * x + P256_B)) % P256_P == 0


def _p256_add(p, q):
    if p is None:
        return q
    if q is None:
        return p
    x1, y1 = p
    x2, y2 = q
    if x1 == x2 and (y1 + y2) % P256_P == 0:
        return None
    if p == q:
        m = (3 * x1 * x1 + P256_A) * pow(2 * y1, -1, P256_P) % P256_P
    else:
        m = (y2 - y1) * pow(x2 - x1, -1, P256_P) % P256_P
    x3 = (m * m - x1 - x2) % P256_P
    y3 = (m * (x1 - x3) - y1) % P256_P
    return x3, y3


def _p256_mul(k, point):
    result = None
    addend = point
    while k:
        if k & 1:
            result = _p256_add(result, addend)
        addend = _p256_add(addend, addend)
        k >>= 1
    return result


def _der_ecdsa_sig(sig):
    if len(sig) < 8 or sig[0] != 0x30:
        raise ValueError("invalid DER signature")
    idx = 1
    length = sig[idx]
    idx += 1
    if length & 0x80:
        n = length & 0x7F
        if n == 0 or n > 2 or idx + n > len(sig):
            raise ValueError("invalid DER signature")
        length = int.from_bytes(sig[idx:idx + n], "big")
        idx += n
    if idx + length > len(sig):
        raise ValueError("invalid DER signature")
    if sig[idx] != 0x02:
        raise ValueError("invalid DER signature")
    rlen = sig[idx + 1]
    r = int.from_bytes(sig[idx + 2:idx + 2 + rlen], "big")
    idx += 2 + rlen
    if idx >= len(sig) or sig[idx] != 0x02:
        raise ValueError("invalid DER signature")
    slen = sig[idx + 1]
    s = int.from_bytes(sig[idx + 2:idx + 2 + slen], "big")
    return r, s


def verify_es256(pub_x, pub_y, message, signature):
    if not _p256_is_on_curve(pub_x, pub_y):
        return False
    r, s = _der_ecdsa_sig(signature)
    if not (1 <= r < P256_N and 1 <= s < P256_N):
        return False
    z = int.from_bytes(hashlib.sha256(message).digest(), "big")
    w = pow(s, -1, P256_N)
    u1 = (z * w) % P256_N
    u2 = (r * w) % P256_N
    point = _p256_add(_p256_mul(u1, P256_G), _p256_mul(u2, (pub_x, pub_y)))
    if point is None:
        return False
    return point[0] % P256_N == r


def verify_rs256(n, e, message, signature):
    if n <= 0 or e <= 0:
        return False
    k = (n.bit_length() + 7) // 8
    digest_info = SHA256_DIGEST_INFO + hashlib.sha256(message).digest()
    if k < len(digest_info) + 11:
        return False
    em = pow(int.from_bytes(signature, "big"), e, n).to_bytes(k, "big")
    ps_len = k - len(digest_info) - 3
    expected = b"\x00\x01" + b"\xff" * ps_len + b"\x00" + digest_info
    return hmac.compare_digest(em, expected)


# --------------------------------------------------------------------------- COSE keys

def parse_cose_key(cose_bytes):
    """Return ``{"alg": int, "name": str, "params": {...}}`` for a COSE_Key."""
    try:
        key = cbor_decode(cose_bytes)
    except Exception:
        raise ValueError("无法解析通行密钥公钥")
    if not isinstance(key, dict):
        raise ValueError("无法解析通行密钥公钥")
    kty = key.get(1)
    alg = key.get(3)
    if alg is None and kty == 2:
        alg = -7
    if alg not in SUPPORTED_ALGS:
        raise ValueError("暂不支持该通行密钥算法，请使用平台通行密钥（ES256 / RS256）")
    if alg == -7:
        if kty != 2 or key.get(-1) != 1:
            raise ValueError("通行密钥公钥格式不正确")
        x, y = key.get(-2), key.get(-3)
        if not isinstance(x, bytes) or not isinstance(y, bytes) or len(x) != 32 or len(y) != 32:
            raise ValueError("通行密钥公钥格式不正确")
        pub = {"x": int.from_bytes(x, "big"), "y": int.from_bytes(y, "big")}
        if not _p256_is_on_curve(pub["x"], pub["y"]):
            raise ValueError("通行密钥公钥不在曲线上")
        return {"alg": alg, "name": SUPPORTED_ALGS[alg], "params": pub}
    if kty != 3:
        raise ValueError("通行密钥公钥格式不正确")
    n, e = key.get(-1), key.get(-2)
    if not isinstance(n, bytes) or not isinstance(e, bytes) or not n or not e:
        raise ValueError("通行密钥公钥格式不正确")
    return {"alg": alg, "name": SUPPORTED_ALGS[alg], "params": {"n": int.from_bytes(n, "big"), "e": int.from_bytes(e, "big")}}


def verify_signature(public_key_b64u, alg, message, signature):
    """Verify ``signature`` over ``message`` with a stored base64url COSE key."""
    try:
        key = parse_cose_key(b64u_decode(public_key_b64u))
    except ValueError:
        return False
    if alg is not None and key["alg"] != alg:
        return False
    if key["alg"] == -7:
        return verify_es256(key["params"]["x"], key["params"]["y"], message, signature)
    return verify_rs256(key["params"]["n"], key["params"]["e"], message, signature)


# --------------------------------------------------------------------------- auth data

def parse_auth_data(raw):
    if len(raw) < 37:
        raise ValueError("authenticatorData 长度不足")
    info = {
        "rp_id_hash": raw[:32],
        "flags": raw[32],
        "sign_count": struct.unpack(">I", raw[33:37])[0],
        "credential_id": None,
        "cose_key": None,
        "aaguid": b"",
    }
    if raw[32] & 0x40:
        if len(raw) < 37 + 16 + 2:
            raise ValueError("attestedCredentialData 长度不足")
        pos = 37 + 16
        cred_len = struct.unpack(">H", raw[pos:pos + 2])[0]
        pos += 2
        if len(raw) < pos + cred_len:
            raise ValueError("credentialId 长度不正确")
        info["aaguid"] = raw[37:53]
        info["credential_id"] = raw[pos:pos + cred_len]
        pos += cred_len
        _, end = _cbor_decode(raw, pos)
        info["cose_key"] = raw[pos:end]
    return info


def read_client_data(credential):
    """Parse ``response.clientDataJSON`` -> dict; raises ValueError when malformed."""
    if not isinstance(credential, dict) or not isinstance(credential.get("response"), dict):
        raise ValueError("通行密钥数据格式不正确")
    raw = b64u_decode(credential["response"].get("clientDataJSON") or "")
    try:
        data = json.loads(raw.decode("utf-8"))
    except Exception:
        raise ValueError("clientDataJSON 格式不正确")
    if not isinstance(data, dict):
        raise ValueError("clientDataJSON 格式不正确")
    return data


def _check_client_data(data, expected_type, expected_origin, expected_challenge):
    if data.get("type") != expected_type:
        raise ValueError("通行密钥操作类型不匹配")
    if expected_challenge and not hmac.compare_digest(str(data.get("challenge") or ""), expected_challenge):
        raise ValueError("通行密钥挑战值不匹配")
    if expected_origin and str(data.get("origin") or "").rstrip("/") != expected_origin.rstrip("/"):
        raise ValueError("通行密钥来源不匹配")
    if data.get("crossOrigin") is True:
        raise ValueError("不支持跨域通行密钥")


def verify_registration(credential, expected_origin, expected_rp_id, expected_challenge=None):
    """Validate a ``webauthn.create`` credential; returns stored-key fields."""
    if not isinstance(credential, dict):
        raise ValueError("通行密钥数据格式不正确")
    if credential.get("type") != "public-key":
        raise ValueError("通行密钥类型不正确")
    resp = credential.get("response") or {}
    client_data = read_client_data(credential)
    _check_client_data(client_data, "webauthn.create", expected_origin,
                       expected_challenge or client_data.get("challenge"))
    att_raw = b64u_decode(resp.get("attestationObject") or "")
    try:
        att = cbor_decode(att_raw)
    except Exception:
        raise ValueError("无法解析通行密钥证明数据")
    if not isinstance(att, dict) or not isinstance(att.get("authData"), bytes):
        raise ValueError("无法解析通行密钥证明数据")
    auth = parse_auth_data(att["authData"])
    if auth["rp_id_hash"] != hashlib.sha256(expected_rp_id.encode("utf-8")).digest():
        raise ValueError("通行密钥与当前站点不匹配")
    flags = auth["flags"]
    if not (flags & 0x01):
        raise ValueError("通行密钥未完成用户验证")
    if not (flags & 0x40) or auth["cose_key"] is None or auth["credential_id"] is None:
        raise ValueError("通行密钥缺少公钥信息")
    cred_id = b64u_encode(auth["credential_id"])
    if credential.get("id") and credential["id"] != cred_id:
        raise ValueError("通行密钥 ID 不匹配")
    key = parse_cose_key(auth["cose_key"])
    transports = resp.get("transports") or []
    if isinstance(transports, list):
        transports = ",".join(str(t) for t in transports if t in ("usb", "nfc", "ble", "internal", "hybrid"))
    else:
        transports = ""
    return {
        "credential_id": cred_id,
        "public_key": b64u_encode(auth["cose_key"]),
        "alg": key["alg"],
        "sign_count": auth["sign_count"],
        "transports": transports,
        "aaguid": format_aaguid(auth.get("aaguid") or b""),
    }


# Well-known passkey providers by AAGUID (community list
# passkey-authenticator-aaguids). Used only to label a passkey so the user can
# tell where it lives; unknown or all-zero AAGUIDs fall back to the device name.
PROVIDERS = {
    "fbfc3007-154e-4ecc-8c0b-6e020557d7bd": "iCloud 钥匙串",
    "dd4ec289-e01d-41c9-bb89-70fa845d4bf2": "iCloud 钥匙串（受管理）",
    "ea9b8d66-4d01-1d21-3ce4-b6b48cb575d4": "Google 密码管理器",
    "adce0002-35bc-c60a-648b-0b25f1f05503": "Chrome（Mac）",
    "08987058-cadc-4b81-b6e1-30de50dcbe96": "Windows Hello",
    "9ddd1817-af5a-4672-a2b9-3e3dd95000a9": "Windows Hello",
    "6028b017-b1d4-4c02-b4b3-afcdafc96bb2": "Windows Hello",
    "bada5566-a7aa-401f-bd96-45619a55120d": "1Password",
    "d548826e-79b4-db40-a3d8-11116f7e8349": "Bitwarden",
    "531126d6-e717-415c-9320-3d9aa6981239": "Dashlane",
    "b84e4048-15dc-4dd0-8640-f4f60813c8af": "NordPass",
    "0ea242b4-43c4-4a1b-8b17-dd6d0b6baec6": "Keeper",
    "53414d53-554e-4700-0000-000000000000": "Samsung Pass",
    "cb69481e-8ff7-4039-93ec-0a2729a154a8": "YubiKey 5",
    "ee882879-721c-4913-9775-3dfcce97072a": "YubiKey 5",
    "fa2b99dc-9e39-4257-8f92-4a30d23c4118": "YubiKey 5（NFC）",
}


def format_aaguid(raw):
    if not raw or len(raw) != 16 or not any(raw):
        return ""
    h = raw.hex()
    return f"{h[:8]}-{h[8:12]}-{h[12:16]}-{h[16:20]}-{h[20:]}"


def provider_name(aaguid):
    return PROVIDERS.get((aaguid or "").lower(), "")


def verify_assertion(credential, expected_origin, expected_rp_id, passkey, expected_challenge=None,
                     require_uv=False):
    """Validate a ``webauthn.get`` assertion against a stored passkey row."""
    if not isinstance(credential, dict):
        raise ValueError("通行密钥数据格式不正确")
    if credential.get("type") != "public-key":
        raise ValueError("通行密钥类型不正确")
    resp = credential.get("response") or {}
    client_data = read_client_data(credential)
    _check_client_data(client_data, "webauthn.get", expected_origin,
                       expected_challenge or client_data.get("challenge"))
    auth_raw = b64u_decode(resp.get("authenticatorData") or "")
    signature = b64u_decode(resp.get("signature") or "")
    auth = parse_auth_data(auth_raw)
    if auth["rp_id_hash"] != hashlib.sha256(expected_rp_id.encode("utf-8")).digest():
        raise ValueError("通行密钥与当前站点不匹配")
    if not (auth["flags"] & 0x01):
        raise ValueError("通行密钥未完成用户验证")
    if require_uv and not (auth["flags"] & 0x04):
        raise ValueError("请在设备上完成指纹、面容或 PIN 验证后再试")
    message = auth_raw + hashlib.sha256(b64u_decode(resp.get("clientDataJSON") or "")).digest()
    if not verify_signature(passkey["public_key"], passkey["alg"], message, signature):
        raise ValueError("通行密钥签名校验失败")
    old_count = int(passkey["sign_count"] or 0)
    new_count = auth["sign_count"]
    if old_count > 0 and new_count <= old_count:
        raise ValueError("通行密钥计数器异常，可能已被克隆")
    return {"sign_count": new_count}


# --------------------------------------------------------------------------- challenges

class ChallengeStore:
    """Short-lived single-use WebAuthn challenges kept in memory."""

    def __init__(self, ttl=CHALLENGE_TTL, max_items=500):
        self.ttl = ttl
        self.max_items = max_items
        self._items = {}
        self._lock = threading.Lock()

    def issue(self, kind, user_id=None, origin="", rp_id=""):
        now = time.time()
        with self._lock:
            if len(self._items) > self.max_items:
                for k, v in list(self._items.items()):
                    if v["expires"] < now:
                        self._items.pop(k, None)
            while len(self._items) >= self.max_items:
                self._items.pop(next(iter(self._items)))
            challenge = b64u_encode(secrets.token_bytes(32))
            self._items[challenge] = {
                "kind": kind,
                "user_id": user_id,
                "origin": origin,
                "rp_id": rp_id,
                "expires": now + self.ttl,
            }
            return challenge

    def consume(self, challenge, kind):
        if not challenge:
            return None
        now = time.time()
        with self._lock:
            item = self._items.pop(challenge, None)
        if not item:
            return None
        if item["expires"] < now or item["kind"] != kind:
            return None
        return item

    def clear(self):
        with self._lock:
            self._items.clear()


challenges = ChallengeStore()
