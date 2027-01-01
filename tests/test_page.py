"""The page and the file it reads: whatever a panel looks at is loaded, and the scan writes it. Run: python tests/test_page.py"""
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
page = (ROOT / "docs" / "index.html").read_text(encoding="utf-8")
code = (ROOT / "scanner" / "scan.py").read_text(encoding="utf-8")

# 1. On Jan 2 2027 two new panels read fields that the loader never took from the file: no error, and nothing to see
used = set(re.findall(r"\bS\.([A-Za-z_]\w*)", page))
given = set(re.findall(r"\bS\.([A-Za-z_]\w*)\s*(?:=(?!=)|\+\+)", page))
first = re.search(r"\bS\s*=\s*\{(.*?)\};", page, re.S).group(1)
given |= set(re.findall(r"(?:^|,)\s*([A-Za-z_]\w*):", first))
assert not used - given, f"read and never set: {sorted(used - given)}"
taken = set(re.findall(r"\bS\.\w+=objs?\(d\.(\w+)\)", page))
public = code[code.index('    public = {"meta":'):code.index("    private = {")]
written = set(re.findall(r'"(\w+)":', public))
assert {"preopen", "ahead", "reachLive", "checkup", "study", "kpi"} <= taken and not taken - written - {"method", "requests"}, sorted(taken - written)

# 2. Every script on it can be read by a browser
node = shutil.which("node")
if node:
    with tempfile.TemporaryDirectory() as tmp:
        for i, body in enumerate(re.findall(r"<script(?![^>]*src)[^>]*>(.*?)</script>", page, re.S)):
            f = Path(tmp) / f"s{i}.js"
            f.write_text(body, encoding="utf-8")
            r = subprocess.run([node, "--check", str(f)], capture_output=True, text=True)
            assert r.returncode == 0, r.stderr[:600]

# 3. The places the scripts write to are there
ids = set(re.findall(r'\bid="([\w-]+)"', page)) | set(re.findall(r'\.id="([\w-]+)"', page))
asked = set(re.findall(r'(?<![\w$])\$\("([\w-]+)"\)', page))
assert not asked - ids, f"no such place: {sorted(asked - ids)}"
print("page checks passed")
