"""
규칙서 검색 (가벼운 RAG)

backend/data/rulebook/ 에 KBO 공식 야구규칙을 .txt/.md 로 넣으면 문단 단위로 잘라 색인합니다.
점수는 한글에 잘 맞는 '글자 2-gram 겹침'으로 계산 (외부 의존성 없음).
→ 과제 확장 포인트: 임베딩 모델 + 벡터 DB(Chroma 등)로 교체하고 Recall@k 비교 실험.
"""
from __future__ import annotations

import math
import re
from collections import Counter
from pathlib import Path


def _grams(text: str) -> Counter:
    t = re.sub(r"\s+", "", text.lower())
    return Counter(t[i : i + 2] for i in range(len(t) - 1))


class RuleIndex:
    def __init__(self, folder: Path, chunk_chars: int = 600):
        self.chunks: list[dict] = []
        for f in sorted(folder.glob("*")):
            if f.suffix.lower() not in (".txt", ".md"):
                continue
            text = f.read_text(encoding="utf-8", errors="ignore")
            buf = ""
            for para in re.split(r"\n\s*\n", text):
                para = para.strip()
                if not para:
                    continue
                if len(buf) + len(para) > chunk_chars and buf:
                    self._add(f.name, buf)
                    buf = ""
                buf += para + "\n"
            if buf:
                self._add(f.name, buf)
        n = len(self.chunks) or 1
        df = Counter(g for c in self.chunks for g in c["grams"])
        self.idf = {g: math.log(1 + n / d) for g, d in df.items()}

    def _add(self, source: str, text: str):
        self.chunks.append({"source": source, "text": text.strip(), "grams": _grams(text)})

    def search(self, query: str, k: int = 3) -> list[dict]:
        if not self.chunks:
            return []
        q = _grams(query)
        scored = []
        for c in self.chunks:
            s = sum(self.idf.get(g, 0) * min(cnt, c["grams"][g]) for g, cnt in q.items() if g in c["grams"])
            if s > 0:
                scored.append((s / math.sqrt(sum(c["grams"].values())), c))
        scored.sort(key=lambda x: -x[0])
        return [{"source": c["source"], "text": c["text"], "score": round(s, 3)} for s, c in scored[:k]]
