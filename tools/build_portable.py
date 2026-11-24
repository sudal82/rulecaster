r"""
다른 PC에서 시연하기 위한 한 파일짜리 HTML 만들기 (설치·서버 없이 크롬에서 열면 됨)
실행:  python tools\build_portable.py   →  시연/RuleCaster_시연.html
"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
html = (ROOT / "listen.html").read_text(encoding="utf-8")
html = re.sub(r'<script src="(js/[^"]+)"></script>', lambda m: "<script>\n" + (ROOT / m.group(1)).read_text(encoding="utf-8").replace("</script", "<\\/script") + "\n</script>", html)
out = ROOT / "시연"
out.mkdir(exist_ok=True)
(out / "RuleCaster_시연.html").write_text(html, encoding="utf-8")
print((out / "RuleCaster_시연.html").stat().st_size, "바이트")
