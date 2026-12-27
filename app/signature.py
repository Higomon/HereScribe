"""Ed25519 の署名（RFC 8032）。更新のファイルが、本物の配布元のものかを確かめる。

標準の部品だけで動かすため、自分で持つ。確かめるのは公開の値だけなので、計算の速さから漏れるものはない。
"""

import hashlib

P = 2**255 - 19
L = 2**252 + 27742317777372353535851937790883648493
D = -121665 * pow(121666, -1, P) % P
ROOT = pow(2, (P - 1) // 4, P)
ZERO = (0, 1, 1, 0)


def add(a, b):
    x, y = (a[1] - a[0]) * (b[1] - b[0]) % P, (a[1] + a[0]) * (b[1] + b[0]) % P
    t, z = 2 * a[3] * b[3] * D % P, 2 * a[2] * b[2] % P
    e, f, g, h = y - x, z - t, z + t, y + x
    return e * f % P, g * h % P, f * g % P, e * h % P


def times(n, a):
    out = ZERO
    while n:
        if n & 1:
            out = add(out, a)
        a, n = add(a, a), n >> 1
    return out


def same(a, b):
    return (a[0] * b[2] - b[0] * a[2]) % P == 0 and (a[1] * b[2] - b[1] * a[2]) % P == 0


def pack(a):
    z = pow(a[2], -1, P)
    return (a[1] * z % P | (a[0] * z % P & 1) << 255).to_bytes(32, "little")


def unpack(data):
    n = int.from_bytes(data, "little")
    y, sign = n & (1 << 255) - 1, n >> 255
    if y >= P:
        raise ValueError
    xx = (y * y - 1) * pow(D * y * y + 1, -1, P) % P
    x = pow(xx, (P + 3) // 8, P)
    if (x * x - xx) % P:
        x = x * ROOT % P
    if (x * x - xx) % P or not x and sign:
        raise ValueError
    x = P - x if x & 1 != sign else x
    return x, y, 1, x * y % P


BASE = unpack((4 * pow(5, -1, P) % P).to_bytes(32, "little"))


def number(*parts):
    return int.from_bytes(hashlib.sha512(b"".join(parts)).digest(), "little") % L


def halves(secret):
    h = hashlib.sha512(secret).digest()
    return int.from_bytes(h[:32], "little") & (1 << 254) - 8 | 1 << 254, h[32:]


def public(secret):
    return pack(times(halves(secret)[0], BASE))


def sign(secret, message):
    a, prefix = halves(secret)
    r = number(prefix, message)
    point = pack(times(r, BASE))
    return point + ((r + number(point, public(secret), message) * a) % L).to_bytes(32, "little")


def verify(key, message, signed):
    if len(key) != 32 or len(signed) != 64:
        return False
    try:
        a, r = unpack(key), unpack(signed[:32])
    except ValueError:
        return False
    s = int.from_bytes(signed[32:], "little")
    return s < L and same(times(s, BASE), add(r, times(number(signed[:32], key, message), a)))
