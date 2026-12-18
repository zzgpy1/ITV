# -*- coding: utf-8 -*-
"""从 TS 流的 SDT 表里读频道名（DVB service_descriptor），用来确认频道序号映射"""
import sys, urllib.request, urllib.parse, concurrent.futures

H = {"User-Agent": "Mozilla/5.0"}


def read_sdt_name(url, want=1500000):
    with urllib.request.urlopen(urllib.request.Request(url, headers=H), timeout=10) as r:
        pl = r.read(4000).decode("utf-8", "replace")
    refs = [l.strip() for l in pl.splitlines() if l.strip() and not l.startswith("#")]
    if not refs:
        return None
    seg = refs[0] if refs[0].startswith("http") else urllib.parse.urljoin(url, refs[0])
    buf = b""
    try:
        with urllib.request.urlopen(urllib.request.Request(seg, headers=H), timeout=12) as r:
            while len(buf) < want:
                chunk = r.read(65536)
                if not chunk:
                    break
                buf += chunk
                # 先粗判：有没有 PID 0x11 的包
                if len(buf) > 200000 and find_sdt(buf):
                    break
    except Exception:
        pass
    return find_sdt(buf)


def find_sdt(buf):
    names = []
    i = 0
    n = len(buf)
    sections = {}
    while i + 188 <= n:
        if buf[i] != 0x47:
            i += 1
            continue
        pkt = buf[i:i + 188]
        pid = ((pkt[1] & 0x1F) << 8) | pkt[2]
        pusi = (pkt[1] >> 6) & 1
        if pid == 0x11:
            afc = (pkt[3] >> 4) & 0x3
            off = 4
            if afc & 0x2:
                off += 1 + pkt[4]
            if afc & 0x1 and off < 188:
                payload = pkt[off:]
                if pusi:
                    ptr = payload[0]
                    sec = payload[1 + ptr:]
                    if sec:
                        sections['cur'] = bytearray(sec)
                elif 'cur' in sections:
                    sections['cur'] += payload
                sec = bytes(sections.get('cur', b''))
                if len(sec) > 3:
                    total = ((sec[1] & 0x0F) << 8) | sec[2]
                    total += 3
                    if len(sec) >= total:
                        try:
                            names.extend(parse_sdt(sec[:total]))
                        except Exception:
                            pass
                        sections.pop('cur', None)
                        if names:
                            return names
        i += 188
    return names or None


def _dvb_text(b):
    if not b:
        return ""
    tag = b[0]
    body = b[1:]
    if tag == 0x01:
        return body.decode("latin-1", "replace")
    for enc in ("utf-8", "gb18030", "big5"):
        try:
            return body.decode(enc)
        except Exception:
            continue
    return body.decode("latin-1", "replace")


def parse_sdt(sec):
    pos = 8  # table_id..section_length(3)+tsid(2)+version(1)+sec_num(1)+last(1)
    end = len(sec) - 4
    out = []
    while pos + 5 <= end:
        loop = ((sec[pos + 3] & 0x0F) << 8) | sec[pos + 4]
        pos += 5
        dpos = pos
        dend = pos + loop
        while dpos + 2 <= dend:
            tag = sec[dpos]
            ln = sec[dpos + 1]
            body = sec[dpos + 2:dpos + 2 + ln]
            if tag == 0x48 and len(body) >= 3:
                plen = body[1]
                q = 2 + plen
                if q < len(body):
                    slen = body[q]
                    name = _dvb_text(body[q + 1:q + 1 + slen])
                    if name:
                        out.append(name)
            dpos += 2 + ln
        pos = dend
    return out


if __name__ == "__main__":
    hosts = {
        "165": "http://124.165.251.82:85/tsfile/live/{:04d}_1.m3u8?key=txiptv&playlive=1&authid=0",
        "169": "http://222.169.85.8:9901/tsfile/live/{:04d}_1.m3u8?key=txiptv&playlive=1&authid=0",
    }
    tasks = [(tag, i, tpl.format(i)) for tag, tpl in hosts.items() for i in range(1, 22)]
    with concurrent.futures.ThreadPoolExecutor(10) as pool:
        for (tag, i, _u), names in zip(tasks, pool.map(lambda t: read_sdt_name(t[2]), tasks)):
            print(f"{tag} {i:04d} -> {names}")
