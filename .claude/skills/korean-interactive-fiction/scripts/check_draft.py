#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""check_draft.py: 한국어 소설 초고 점검기 (표준 라이브러리만 사용).

    python3 check_draft.py 원고.md [원고2.md ...] [--pov 2|1|3] [--json]

리듬 수치를 references/rhythm-baseline.md의 기준선과 비교하고,
references/taboo-ko-fiction.md 중 정규식으로 잡을 수 있는 패턴이 나온 줄을 짚는다.
WARN은 다시 읽어 볼 곳이지 자동으로 고칠 곳이 아니다.

원고 형식: 마크다운. 제목(#), 표(|), 인용 블록(>, 선택지용), 코드 블록, 목록("- ")은
본문에서 뺀다. "{플래그}"로 시작하는 조건부 줄은 표지만 떼고 본문으로 센다.
"-글자"나 "["로 시작하는 줄은 뉴스, 게시판, 시스템창 줄로 센다.
"""
import argparse
import json
import re
import statistics as st
import sys

# ---------------------------------------------------------------- 기준선
BANDS = {
    "sent_mean": (20, 30),
    "sent_stdev_min": 12,
    "short_pct": (15, 40),
    "long_pct_max": 8,
    "one_sent_para_pct_min": 45,
    "para_mean_max": 60,
    "dialogue_pct": (15, 45),  # 참고만
    "past_pct_max_2p": 15,      # 2인칭 현재형일 때
    "dangsin_per_1k_max": 6,
}

DQ = re.compile(r'^[\"“”「『]')
SQ = re.compile(r"^[‘'’]")
SYS = re.compile(r"^(-\S|└|\[)")
COND = re.compile(r"^\{!?[^}]+\}\s*")
SENT_SPLIT = re.compile(r"(?<=[.!?…])\s+")
COND_LINES = set()  # 조건부 줄 번호 (경로마다 하나만 보이므로 연속 계산을 끊는다)
SCENE_BREAKS = set()  # 제목, 선택지, 구분선 줄 번호 (패시지 경계)


def jong(ch):
    """한글 음절의 받침 번호 (없으면 0, 한글 아니면 -1)."""
    c = ord(ch) - 0xAC00
    if 0 <= c < 11172:
        return c % 28
    return -1


def classify_ending(s):
    s = re.sub(r"[.!?…·\s\"”’'~]+$", "", s)
    if len(s) < 2 or s[-1] != "다":
        return "other"
    prev = s[-2]
    if prev in "있없":
        return "state"
    j = jong(prev)
    if j == 20:  # ㅆ: -었다/-았다/-였다/-했다
        return "past"
    if j == 4:   # ㄴ: -ㄴ다/-는다
        return "present"
    return "state"  # 이다, 형용사 -다


# ---------------------------------------------------------------- 패턴
# (id, 정규식, 설명, 심각도)
PATTERNS = [
    ("E1", r"(두려움|공포|분노|슬픔|기쁨|안도|절망|불안|긴장감|설렘|희열|죄책감|수치심)(을|를|이|가)\s*(느낀|느꼈|느껴|치밀|밀려|솟구)", "감정 이름 붙이기", "S1/S2"),
    ("E1", r"(두렵|무섭|화가 나|슬프|기쁘|불안하|설레)(다|ㄴ다|었다|웠다)[.!]?$", "감정을 서술로 정함", "S1/S2"),
    ("E3", r"(그제야|비로소|마침내)\s*\S*\s*(깨닫|알게 되|이해하)", "깨달음 요약", "S1"),
    ("E3", r"(라는|다는)\s*(것을|사실을)\s*(깨달|알았|알게)", "교훈형 정리", "S1"),
    ("E4", r"(이|가)\s*아니(었)?다\.\s*\S+(였|이었|이)다", "부정 짝 (X가 아니다. Y다)", "S2"),
    ("B1", r"(주먹을\s*(꽉\s*)?쥐|입술을\s*(질끈\s*)?깨물|침을\s*꿀꺽|숨을\s*삼키|심장이\s*(쿵|철렁)|등골이\s*(서늘|오싹)|어금니를\s*(꽉\s*)?깨물)", "상투적 신체 반응", "S2"),
    ("M1", r"마치", "'마치' 비유", "S2(장면당 3회+)"),
    ("T4", r"(되어지|보여지|만들어지|이루어지)", "이중 피동 또는 번역투 피동", "S1/S2"),
    ("T5", r"(을|를)\s*가지고\s*있", "'가지고 있다' 번역투", "S2"),
    ("T3", r"(에\s*대해|에\s*대하여|를\s*통해|을\s*통해|에\s*있어)", "번역투 조사", "S2"),
    ("R4", r"^(그리고|하지만|그러나|또한|게다가|따라서)\s", "문두 접속사", "S2"),
]


def prose_lines(text):
    out = []  # (lineno, kind, text)
    in_code = False
    for i, raw in enumerate(text.splitlines(), 1):
        s = raw.strip()
        if s.startswith("```") or s.startswith("~~~"):
            in_code = not in_code
            continue
        if in_code or not s:
            continue
        if re.match(r"#{1,6}\s", s) or s.startswith(">") or re.match(r"^(---+|\*\*\*+|===+)$", s):
            SCENE_BREAKS.add(i)
            continue
        if s.startswith("|"):
            continue
        if re.match(r"^([-*+]\s|\d+[.)]\s)", s):
            continue
        if s.startswith("<!--"):
            continue
        is_cond = bool(COND.match(s))
        s = COND.sub("", s)
        if not s:
            continue
        if is_cond:
            COND_LINES.add(i)
        if DQ.match(s):
            kind = "dialogue"
        elif SQ.match(s):
            kind = "thought"
        elif SYS.match(s):
            kind = "system"
        else:
            kind = "narration"
        out.append((i, kind, s))
    return out


def analyze(text, pov):
    lines = prose_lines(text)
    narr = [(i, s) for i, k, s in lines if k == "narration"]
    n_dlg = sum(1 for _, k, _ in lines if k == "dialogue")
    sents = []
    para_sents = []
    for i, s in narr:
        parts = [p.strip() for p in SENT_SPLIT.split(s) if len(p.strip()) >= 2]
        para_sents.append(len(parts))
        sents.extend((i, p) for p in parts)
    L = [len(p) for _, p in sents]
    chars = sum(len(s) for _, _, s in lines)
    res = {"chars": chars, "lines": len(lines), "narr_sentences": len(sents)}
    if len(L) < 5:
        res["note"] = "서술 문장이 너무 적어 리듬 수치를 내지 않는다"
        return res, []
    ends = [classify_ending(p) for _, p in sents]
    res.update({
        "sent_mean": round(st.mean(L), 1),
        "sent_stdev": round(st.pstdev(L), 1),
        "short_pct": round(100 * sum(x <= 15 for x in L) / len(L), 1),
        "long_pct": round(100 * sum(x >= 60 for x in L) / len(L), 1),
        "para_mean": round(st.mean(len(s) for _, s in narr), 1),
        "one_sent_para_pct": round(100 * sum(n <= 1 for n in para_sents) / len(para_sents), 1),
        "dialogue_pct": round(100 * n_dlg / len(lines), 1),
        "past_pct": round(100 * ends.count("past") / len(ends), 1),
        "present_pct": round(100 * ends.count("present") / len(ends), 1),
        "dangsin_per_1k": round(1000 * len(re.findall(r"당신", text)) / max(chars, 1), 2),
    })

    # 같은 종결 연속 (R2): '-ㄴ다' 동작 종결이 5문장 넘게 이어짐.
    # 대사, 속생각, 시스템 줄이 끼면 연속이 끊긴 것으로 본다.
    # 조건부 줄은 경로마다 하나만 보이므로 그 앞뒤에서도 끊는다.
    breaks = {i for i, k, _ in lines if k != "narration"} | SCENE_BREAKS
    run, worst, last = 0, (0, 0), None
    for (i, _), e in zip(sents, ends):
        if last is not None and (any(last < b < i for b in breaks)
                                 or (last != i and (last in COND_LINES or i in COND_LINES))):
            run = 0
        run = run + 1 if e == "present" else 0
        last = i
        if run > worst[0]:
            worst = (run, i)
    res["max_present_run"] = worst[0]

    hits = []
    for i, k, s in lines:
        for pid, rx, desc, sev in PATTERNS:
            if pid == "R4" and k != "narration":
                continue
            if re.search(rx, s):
                hits.append({"line": i, "id": pid, "severity": sev, "what": desc, "text": s[:60]})
    if worst[0] > 4:
        hits.append({"line": worst[1], "id": "R2", "severity": "S2",
                     "what": f"'-ㄴ다' 종결 {worst[0]}문장 연속", "text": ""})
    return res, hits


def verdicts(r, pov):
    if "sent_mean" not in r:
        return []
    B = BANDS
    rows = [
        ("서술 문장 평균 길이", r["sent_mean"], f"{B['sent_mean'][0]}~{B['sent_mean'][1]}자",
         B["sent_mean"][0] <= r["sent_mean"] <= B["sent_mean"][1]),
        ("문장 길이 표준편차", r["sent_stdev"], f"{B['sent_stdev_min']} 이상", r["sent_stdev"] >= B["sent_stdev_min"]),
        ("15자 이하 짧은 문장 %", r["short_pct"], f"{B['short_pct'][0]}~{B['short_pct'][1]}",
         B["short_pct"][0] <= r["short_pct"] <= B["short_pct"][1]),
        ("60자 이상 긴 문장 %", r["long_pct"], f"{B['long_pct_max']} 이하", r["long_pct"] <= B["long_pct_max"]),
        ("한 문장 문단 %", r["one_sent_para_pct"], f"{B['one_sent_para_pct_min']} 이상",
         r["one_sent_para_pct"] >= B["one_sent_para_pct_min"]),
        ("서술 문단 평균 길이", r["para_mean"], f"{B['para_mean_max']}자 이하", r["para_mean"] <= B["para_mean_max"]),
        ("대사 줄 % (참고)", r["dialogue_pct"], f"{B['dialogue_pct'][0]}~{B['dialogue_pct'][1]}",
         B["dialogue_pct"][0] <= r["dialogue_pct"] <= B["dialogue_pct"][1]),
    ]
    if pov == "2":
        rows += [
            ("과거형 '-었다' 종결 %", r["past_pct"], f"{B['past_pct_max_2p']} 이하", r["past_pct"] <= B["past_pct_max_2p"]),
            ("'당신' 1천 자당", r["dangsin_per_1k"], f"{B['dangsin_per_1k_max']} 이하",
             r["dangsin_per_1k"] <= B["dangsin_per_1k_max"]),
        ]
    return rows


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("files", nargs="+")
    ap.add_argument("--pov", choices=["1", "2", "3"], default="2", help="시점 (기본 2인칭)")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    text = "\n".join(open(f, encoding="utf-8").read() for f in a.files)
    r, hits = analyze(text, a.pov)
    rows = verdicts(r, a.pov)
    if a.json:
        print(json.dumps({"metrics": r, "checks": [dict(zip(("name", "value", "band", "pass"), x)) for x in rows],
                          "hits": hits}, ensure_ascii=False, indent=1))
        return
    print(f"# 점검: {', '.join(a.files)}  (시점 {a.pov}인칭, {r['chars']}자, 서술 문장 {r['narr_sentences']}개)\n")
    if "note" in r:
        print(r["note"])
    for name, val, band, ok in rows:
        print(f"{'PASS' if ok else 'WARN'}  {name}: {val}  (기준 {band})")
    if "present_pct" in r:
        print(f"      참고: 현재형 '-ㄴ다' {r['present_pct']}%, 최장 '-ㄴ다' 연속 {r['max_present_run']}문장")
    print(f"\n## 패턴 {len(hits)}건")
    for h in hits:
        print(f"L{h['line']:>4}  {h['id']} [{h['severity']}] {h['what']}  {h['text']}")
    m1 = sum(1 for h in hits if h["id"] == "M1")
    if m1:
        print(f"\n'마치' 총 {m1}회: 한 장면에 3회 이상이면 줄인다.")


if __name__ == "__main__":
    main()
