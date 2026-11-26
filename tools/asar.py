"""Minimal ASAR read/repack helpers (Electron app.asar)."""
import struct, json, hashlib, io, os

class Asar:
    def __init__(self, path):
        self.path = path
        with open(path, 'rb') as f:
            head = f.read(16)
            self.pickle_size = struct.unpack('<I', head[4:8])[0]
            self.header_json_size = struct.unpack('<I', head[12:16])[0]
            self.base = 8 + self.pickle_size
            f.seek(0)
            raw = f.read(self.base)
            self.header_bytes = raw[8 + 8: 8 + 8 + self.header_json_size]
            self.header = json.loads(self.header_bytes.decode('utf-8'))
            self.prefix = raw[:16]
        self.size = os.path.getsize(path)

    def entries(self):
        """Yield (path, meta) for every file entry, in header order."""
        def walk(node, prefix):
            for name, meta in node.get('files', {}).items():
                p = prefix + '/' + name
                if 'files' in meta:
                    yield from walk(meta, p)
                else:
                    yield p, meta
        yield from walk(self.header, '')

    def read(self, path):
        meta = self.meta(path)
        with open(self.path, 'rb') as f:
            f.seek(self.base + int(meta['offset']))
            return f.read(int(meta['size']))

    def meta(self, path):
        node = self.header
        for part in path.strip('/').split('/'):
            node = node['files'][part]
        return node

    def read_all(self):
        """Return {path: bytes} for every packed entry."""
        out = {}
        with open(self.path, 'rb') as f:
            f.seek(self.base)
            blob = f.read()
        for p, meta in self.entries():
            if 'offset' not in meta:
                continue
            off = int(meta['offset']); size = int(meta['size'])
            out[p] = blob[off:off + size]
        return out


def dump_header(header):
    return json.dumps(header, separators=(',', ':'), ensure_ascii=False).encode('utf-8')


def build(header, data, out_path):
    """Write an asar from a header tree and {path: bytes}, recomputing offsets/integrity."""
    ordered = []

    def walk(node, prefix):
        for name, meta in node.get('files', {}).items():
            p = prefix + '/' + name
            if 'files' in meta:
                walk(meta, p)
            else:
                ordered.append((p, meta))

    walk(header, '')

    offset = 0
    chunks = []
    for p, meta in ordered:
        if 'offset' not in meta:
            continue
        blob = data[p]
        meta['size'] = len(blob)
        meta['offset'] = str(offset)
        integ = meta.get('integrity')
        if integ is not None:
            block = integ['blockSize']
            integ['hash'] = hashlib.sha256(blob).hexdigest()
            integ['blocks'] = [hashlib.sha256(blob[i:i + block]).hexdigest()
                               for i in range(0, max(len(blob), 1), block)]
        chunks.append(blob)
        offset += len(blob)

    header_bytes = dump_header(header)
    pad = (4 - (len(header_bytes) % 4)) % 4
    header_padded = header_bytes + b'\0' * pad
    # Chromium pickle nesting: [4][8+len(padded)][4+len(padded)][len(header)]<padded>
    with open(out_path, 'wb') as f:
        f.write(struct.pack('<I', 4))
        f.write(struct.pack('<I', 8 + len(header_padded)))
        f.write(struct.pack('<I', 4 + len(header_padded)))
        f.write(struct.pack('<I', len(header_bytes)))
        f.write(header_padded)
        for c in chunks:
            f.write(c)
    return out_path
