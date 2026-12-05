#!/usr/bin/env python3
"""
gp50tool - English UI patcher and flasher for the Valeton GP-50 (unofficial).

Takes the OFFICIAL firmware file you downloaded from Valeton, replaces the Chinese
menu text with English (Valeton's own English strings where they fit), and either
writes a patched .bin or flashes the pedal directly over USB-MIDI.

    python3 gp50tool.py info   "Valeton GP-50 V1.1.0.bin"
    python3 gp50tool.py patch  "Valeton GP-50 V1.1.0.bin"          # writes *-English.bin + report
    python3 gp50tool.py ports                                     # list MIDI ports
    python3 gp50tool.py flash  "Valeton GP-50 V1.1.0.bin"          # patch + flash (pedal in recovery mode)
    python3 gp50tool.py flash --stock "Valeton GP-50 V1.1.0.bin"   # flash unmodified (restore / test)

Flashing needs:  pip3 install python-rtmidi
Use at your own risk. Not affiliated with Valeton. See README.md.
"""
import argparse
import json
import os
import struct
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))

# --------------------------------------------------------------------------- checksums

_MODBUS = []
for _i in range(256):
    _c = _i
    for _ in range(8):
        _c = (_c >> 1) ^ 0xA001 if _c & 1 else _c >> 1
    _MODBUS.append(_c)


def crc16_modbus(data):
    """CRC-16/MODBUS - used for the file checksum (header @4) and each section (header table)."""
    c = 0xFFFF
    for b in data:
        c = (c >> 8) ^ _MODBUS[(c ^ b) & 0xFF]
    return c


def crc8(data):
    """CRC-8 (poly 0x07, init 0) - used in every SysEx packet."""
    c = 0
    for x in data:
        c ^= x
        for _ in range(8):
            c = ((c << 1) ^ 0x07) & 0xFF if c & 0x80 else (c << 1) & 0xFF
    return c

# --------------------------------------------------------------------------- LZO1X


class LzoError(Exception):
    pass


def lzo1x_decompress(src, ip=0):
    out = bytearray()
    n = len(src)

    def get():
        nonlocal ip
        if ip >= n:
            raise LzoError("input overrun")
        b = src[ip]
        ip += 1
        return b

    def copy_match(dist, length):
        if dist <= 0 or dist > len(out):
            raise LzoError("bad back-reference")
        s = len(out) - dist
        for i in range(length):
            out.append(out[s + i])

    def lit(k):
        nonlocal ip
        if ip + k > n:
            raise LzoError("literal overrun")
        out.extend(src[ip:ip + k])
        ip += k

    t = get()
    if t > 17:
        t -= 17
        lit(t)
        state = 'match_next' if t < 4 else 'first_literal_run'
    else:
        ip -= 1
        state = 'loop'
    while True:
        if state == 'loop':
            t = get()
            if t >= 16:
                state = 'match'
            else:
                if t == 0:
                    while src[ip] == 0:
                        t += 255
                        ip += 1
                    t += 15 + get()
                lit(t + 3)
                state = 'first_literal_run'
            continue
        if state == 'first_literal_run':
            t = get()
            if t >= 16:
                state = 'match'
                continue
            dist = (1 + 0x0800) + (t >> 2) + (get() << 2)
            copy_match(dist, 3)
            t = src[ip - 2] & 3
            state = 'trail'
            continue
        if state == 'match_next':
            t = get()
            state = 'match'
            continue
        if state == 'match':
            if t >= 64:
                dist = 1 + ((t >> 2) & 7) + (get() << 3)
                copy_match(dist, (t >> 5) + 1)
                t = src[ip - 2] & 3
            elif t >= 32:
                t &= 31
                if t == 0:
                    while src[ip] == 0:
                        t += 255
                        ip += 1
                    t += 31 + get()
                b0 = get()
                b1 = get()
                copy_match(1 + ((b0 | (b1 << 8)) >> 2), t + 2)
                t = b0 & 3
            elif t >= 16:
                dist = (t & 8) << 11
                t &= 7
                if t == 0:
                    while src[ip] == 0:
                        t += 255
                        ip += 1
                    t += 7 + get()
                b0 = get()
                b1 = get()
                dist += (b0 | (b1 << 8)) >> 2
                if dist == 0:
                    return bytes(out), ip
                copy_match(dist + 0x4000, t + 2)
                t = b0 & 3
            else:
                dist = 1 + (t >> 2) + (get() << 2)
                copy_match(dist, 2)
                t = src[ip - 2] & 3
            state = 'trail'
            continue
        if state == 'trail':
            if t == 0:
                state = 'loop'
                continue
            lit(t)
            t = get()
            state = 'match'
            continue


def lzo1x_compress(src):
    """Simple greedy LZO1X encoder (output is standard LZO1X, decodable by minilzo)."""
    n = len(src)
    out = bytearray()
    last = None
    first = True

    def ext(v):
        while v > 255:
            out.append(0)
            v -= 255
        out.append(v)

    def literals(a, b):
        nonlocal first
        L = b - a
        if L == 0:
            return
        if not first and L <= 3:
            out[last] |= L
        else:
            t = L - 3
            if t <= 15:
                out.append(t)
            else:
                out.append(0)
                ext(t - 15)
        out.extend(src[a:b])
        first = False

    def match(dist, m):
        nonlocal last
        if m <= 8 and dist <= 0x0800:
            d = dist - 1
            out.append(((m - 1) << 5) | ((d & 7) << 2))
            last = len(out) - 1
            out.append(d >> 3)
        elif dist <= 0x4000:
            if m - 2 <= 31:
                out.append(0x20 | (m - 2))
            else:
                out.append(0x20)
                ext(m - 2 - 31)
            v = (dist - 1) << 2
            last = len(out)
            out.extend((v & 0xFF, v >> 8))
        else:
            d = dist - 0x4000
            h = 8 if d & 0x4000 else 0
            if m - 2 <= 7:
                out.append(0x10 | h | (m - 2))
            else:
                out.append(0x10 | h)
                ext(m - 2 - 7)
            v = (d & 0x3FFF) << 2
            last = len(out)
            out.extend((v & 0xFF, v >> 8))

    head = {}
    ip = 4
    lit_start = 0
    while ip < n - 4:
        key = src[ip:ip + 4]
        cand = head.get(key)
        head[key] = ip
        if cand is not None and 0 < ip - cand <= 0xBFFF:
            m = 4
            while ip + m < n and m < 0x10000 and src[cand + m] == src[ip + m]:
                m += 1
            literals(lit_start, ip)
            match(ip - cand, m)
            for j in range(ip + 1, min(ip + m, n - 4)):
                head[src[j:j + 4]] = j
            ip += m
            lit_start = ip
            continue
        ip += 1
    literals(lit_start, n)
    out += b'\x11\x00\x00'
    return bytes(out)

# --------------------------------------------------------------------------- HTFW container

HDR_LEN = 0x88
SEC_TABLE = 0x38


class Firmware:
    def __init__(self, path):
        self.path = path
        raw = open(path, 'rb').read()
        if raw[:4] != b'HTFW':
            sys.exit("Not a Valeton HTFW firmware file.")
        self.raw = raw
        self.device = raw[0x0C:0x1C].split(b'\0')[0].decode('ascii', 'replace')
        if struct.unpack_from('<I', raw, 8)[0] != len(raw):
            sys.exit("File size does not match its header - damaged download?")
        if struct.unpack_from('>H', raw, 4)[0] != crc16_modbus(raw[6:]):
            sys.exit("File checksum mismatch - damaged download? Re-download the official file.")
        total = struct.unpack_from('<I', raw, 0x24)[0]
        if len(raw) == HDR_LEN + total:
            self.compressed = False
            self.image = raw[HDR_LEN:]
        else:
            self.compressed = True
            usize = struct.unpack_from('<I', raw, HDR_LEN)[0]
            self.image, end = lzo1x_decompress(raw, HDR_LEN + 4)
            if len(self.image) != usize or end != len(raw):
                sys.exit("Decompression failed - unsupported firmware layout.")
        self.sections = []
        for o in range(SEC_TABLE, HDR_LEN, 16):
            crc = struct.unpack_from('>H', raw, o)[0]
            stype = raw[o + 3]
            off, size = struct.unpack_from('<II', raw, o + 8)
            self.sections.append([o, stype, off, size, crc])
            if crc16_modbus(self.image[off:off + size]) != crc:
                sys.exit("Section %s checksum mismatch - unsupported or damaged file." % chr(stype))
        self.version = self.image[8:12].decode('ascii', 'replace')

    def section_data(self, image=None):
        img = self.image if image is None else image
        return [(s[1], img[s[2]:s[2] + s[3]]) for s in self.sections]

    def build(self, image):
        """Rebuild a complete .bin (same layout as the input) with all checksums fixed."""
        hdr = bytearray(self.raw[:HDR_LEN])
        for o, stype, off, size, _ in self.sections:
            struct.pack_into('>H', hdr, o, crc16_modbus(image[off:off + size]))
        if self.compressed:
            f = hdr + struct.pack('<I', len(image)) + lzo1x_compress(image)
        else:
            f = hdr + image
        struct.pack_into('<I', f, 8, len(f))
        struct.pack_into('>H', f, 4, crc16_modbus(bytes(f[6:])))  # stored big-endian, like the section CRCs
        return bytes(f)

# --------------------------------------------------------------------------- translation


def _h(b):
    import hashlib
    return hashlib.sha1(b).hexdigest()[:10]


def load_maps():
    """translations.json holds NO Valeton text: Chinese strings are identified by a short SHA-1
    fingerprint, and Valeton's own English wording is referenced by its position in the English
    table of the user's firmware (with a fingerprint check). Only our/community short forms are text."""
    with open(os.path.join(HERE, 'translations.json'), encoding='utf-8') as fh:
        return json.load(fh)


def _tables(img):
    cn = img.find('\u7b80\u4f53\u4e2d\u6587'.encode('utf-8'))   # the "Simplified Chinese" label
    en = img.find(b'English\0', cn)
    if cn < 0 or en < 0 or en - cn > 0x4000:
        sys.exit("Could not find the UI text tables - unsupported firmware version.")
    return cn, en


def _en_strings(img, en):
    """Valeton's English UI strings, in table order, read from the user's own firmware."""
    out = []
    i = en
    while i < len(img):
        while img[i] == 0:
            i += 1
        s = i
        while img[i] != 0:
            i += 1
        b = bytes(img[s:i])
        try:
            t = b.decode('utf-8')
        except UnicodeDecodeError:
            break
        if any(ord(c) < 9 for c in t) or any(c >= 0xE4 for c in b):
            break
        out.append(b)
    return out


def translate(image):
    """Replace Chinese UI strings in the CN text table with English, in place (no code moves)."""
    maps = load_maps()
    img = bytearray(image)
    cn, en = _tables(img)
    en_list = _en_strings(img, en)
    slots = []
    i = cn
    while i < en:
        if img[i] != 0:
            s = i
            while img[i] != 0:
                i += 1
            slots.append((s, i))
        i += 1
    report = {'replaced': 0, 'kept': [], 'details': []}
    for k, (s, e) in enumerate(slots):
        text = bytes(img[s:e])
        if not any(c >= 0xE4 for c in text):
            continue
        key = _h(text)
        space = (slots[k + 1][0] if k + 1 < len(slots) else en) - s
        cands = []
        ent = maps['entries'].get(key)
        if ent:
            if 'en' in ent and ent['en'] < len(en_list) and _h(en_list[ent['en']]) == ent['en_hash']:
                cands.append(en_list[ent['en']])
            if 'text' in ent:
                cands.append(ent['text'].encode('utf-8'))
        if key in maps['community']:
            cands.append(maps['community'][key].encode('utf-8'))
        choice = next((c for c in cands if len(c) + 1 <= space), None)
        zh = text.decode('utf-8', 'replace')
        if choice is None:
            report['kept'].append(zh)
            continue
        img[s:s + space] = choice + b'\0' * (space - len(choice))
        report['replaced'] += 1
        report['details'].append((zh, choice.decode('utf-8')))
    return bytes(img), report

# --------------------------------------------------------------------------- MIDI protocol


def frame(payload, tot=1, seq=0):
    body = bytes([tot, seq, len(payload)]) + bytes(payload)
    body = bytes([crc8(body)]) + body
    out = [0xF0]
    for b in body:
        out += [b >> 4, b & 15]
    out.append(0xF7)
    return out


def unframe(msg):
    if len(msg) < 10 or msg[0] != 0xF0:
        return None
    b = bytes((msg[i] << 4) | msg[i + 1] for i in range(1, len(msg) - 2, 2))
    return b[4:4 + b[3]]


class Pedal:
    def __init__(self, name='GP-50'):
        try:
            import rtmidi
        except ImportError:
            sys.exit("Flashing needs python-rtmidi:  pip3 install python-rtmidi")
        import queue
        self.q = queue.Queue()
        self.mo = rtmidi.MidiOut()
        self.mi = rtmidi.MidiIn()
        self.mi.ignore_types(sysex=False, timing=True, active_sense=True)
        oi = [i for i, p in enumerate(self.mo.get_ports()) if name.upper() in p.upper()]
        ii = [i for i, p in enumerate(self.mi.get_ports()) if name.upper() in p.upper()]
        if not oi or not ii:
            sys.exit("GP-50 MIDI ports not found. Is the pedal connected (and Valeton Suite closed)?\n"
                     "Available: %s" % self.mo.get_ports())
        self.mo.open_port(oi[0])
        self.mi.open_port(ii[0])
        self.mi.set_callback(self._cb)

    def _cb(self, event, data=None):
        p = unframe(event[0])
        if p is not None:
            self.q.put(p)

    def send(self, payload, tot=1, seq=0):
        self.mo.send_message(frame(payload, tot, seq))

    def drain(self):
        while not self.q.empty():
            self.q.get_nowait()

    def status(self, timeout):
        """Wait for the pedal's '14 08 xx' status reply; returns xx or -1 on timeout."""
        import queue
        end = time.time() + timeout
        while True:
            left = end - time.time()
            if left <= 0:
                return -1
            try:
                p = self.q.get(timeout=left)
            except queue.Empty:
                return -1
            if len(p) >= 3 and p[0] == 0x14 and p[1] == 0x08:
                return p[2]

    def close(self):
        self.mi.close_port()
        self.mo.close_port()


def flash_sections(link, version, sections, log=print):
    """Bootloader update sequence, as captured from Valeton Suite 2.1.0."""
    hello = [0x11, 0x69] + list(version.encode('ascii')) + [0x00]
    answered = False
    for _ in range(20):
        link.send(hello)
        if link.status(0.3) >= 0:
            answered = True
    if not answered:
        raise RuntimeError("The pedal did not answer. Is it on the 'Firmware Update/Restore' screen?")
    time.sleep(1.0)
    link.drain()
    link.send([0x11, 0x60])
    if link.status(5) != 0:
        raise RuntimeError("Pedal refused to start the update. Nothing was written.")
    log("Update started - do NOT unplug the pedal until this says DONE.")
    for stype, data in sections:
        stream = bytes([0x11, stype]) + data
        L = len(stream)
        pk = (L + 18) // 19
        link.drain()
        link.send([0x11, 0x61, stype, 0x00, 0x00, 0x00] + list(struct.pack('<II', pk, L)))
        if link.status(10) != 0:
            raise RuntimeError("Section %s was rejected by the pedal." % chr(stype))
        seq = 0
        t0 = time.time()
        for i in range(pk):
            link.send(stream[i * 19:i * 19 + 19], tot=0xFF, seq=seq)
            seq = (seq + 1) & 0xFF
            if link.status(3) != 0:
                raise RuntimeError("No OK for packet %d/%d of section %s." % (i + 1, pk, chr(stype)))
            if i % 2000 == 0 or i == pk - 1:
                log("  section %s: %5.1f%%  (%.0fs)" % (chr(stype), 100.0 * (i + 1) / pk, time.time() - t0))
        link.send([0x11, 0x6E, stype, 0x00])
        if link.status(10) != 0:
            raise RuntimeError("Section %s end was not acknowledged." % chr(stype))
    link.send([0x11, 0x6E, 0x6E, 0x00])
    link.status(10)
    log("DONE. The pedal should restart by itself.")

# --------------------------------------------------------------------------- CLI


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest='cmd', required=True)
    p = sub.add_parser('info'); p.add_argument('firmware')
    p = sub.add_parser('patch'); p.add_argument('firmware'); p.add_argument('-o', '--output')
    sub.add_parser('ports')
    p = sub.add_parser('plan', help='write a .plan file for the Windows PowerShell flasher')
    p.add_argument('firmware'); p.add_argument('--stock', action='store_true'); p.add_argument('-o', '--output')
    p = sub.add_parser('flash'); p.add_argument('firmware')
    p.add_argument('--stock', action='store_true', help='flash the official firmware unmodified')
    a = ap.parse_args()

    if a.cmd == 'ports':
        import rtmidi
        print("MIDI out:", rtmidi.MidiOut().get_ports())
        print("MIDI in: ", rtmidi.MidiIn().get_ports())
        return

    fw = Firmware(a.firmware)
    print("Device %s, firmware %s, %s, %d sections - all checksums OK"
          % (fw.device, fw.version, 'compressed' if fw.compressed else 'uncompressed', len(fw.sections)))
    if fw.device != 'GP-50':
        sys.exit("This tool is only for the GP-50.")
    if a.cmd == 'info':
        return

    if a.cmd == 'patch' or not getattr(a, 'stock', False):
        image, rep = translate(fw.image)
        print("Translated %d strings to English; %d left unchanged%s"
              % (rep['replaced'], len(rep['kept']), (': ' + ', '.join(rep['kept'])) if rep['kept'] else ''))
    else:
        image = fw.image

    if a.cmd == 'patch':
        out = a.output or os.path.splitext(a.firmware)[0] + '-English.bin'
        data = fw.build(image)
        open(out, 'wb').write(data)
        Firmware(out)  # re-open and re-verify everything
        with open(os.path.splitext(out)[0] + '-translations.txt', 'w', encoding='utf-8') as fh:
            for zh, en in rep['details']:
                fh.write('%s\t%s\n' % (zh, en.replace('\n', ' | ')))
        print("Wrote %s (verified). You can try installing it with Valeton Suite (Firmware Update > Manual Update); if the Suite refuses it, use 'flash'." % out)
        return

    if a.cmd == 'plan':
        out = a.output or os.path.splitext(a.firmware)[0] + ('-stock' if a.stock else '-English') + '.plan'
        buf = bytearray(b'GP50PLAN' + fw.version.encode('ascii')[:4] + bytes([len(fw.sections)]))
        for stype, data in fw.section_data(image):
            buf += bytes([stype]) + struct.pack('<IH', len(data), crc16_modbus(data)) + data
        open(out, 'wb').write(buf)
        print("Wrote", out)
        return

    print("\nPut the pedal in RECOVERY MODE: hold PARA + Footswitch A while powering on,")
    print("then connect USB. Close Valeton Suite.")
    input("Press Enter when the pedal shows 'Firmware Update/Restore'... ")
    link = Pedal()
    try:
        flash_sections(link, fw.version, fw.section_data(image))
    except RuntimeError as e:
        print("\nSTOPPED:", e)
        print("The pedal stays in recovery mode. Flash the official file with Valeton Suite to restore it.")
        sys.exit(1)
    finally:
        link.close()


if __name__ == '__main__':
    main()
