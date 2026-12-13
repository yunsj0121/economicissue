"""Mobile copy formatting shared by manual and generated drafts."""
import copy
import re


_VISUAL_META = (
    r"(?:원문|보고서|자료)(?:\s*(?:기준(?:으로)?|수치(?:를)?|내용(?:을)?))?\s*(?:재구성|정리)한\s*(?:표|그래프|이미지)(?:입니다|예요|이에요)?",
    r"실제\s*적용\s*금리(?:가|는)?\s*(?:아님|아닙니다|아니에요)",
    r"원문\s*캡처\s*(?:아님|아닙니다|아니에요)",
    r"(?:연구소의\s*)?공식\s*(?:조사\s*항목|권고)(?:이|가)?\s*(?:아님|아닙니다|아니에요)",
    r"본문의\s*가계\s*점검\s*기준",
    r"직접\s*계산(?:한)?(?:\s*가상\s*비교)?",
    r"자료\s*발췌\s*·\s*해설",
)


def visual_text(text):
    """Drop standalone production labels, preserving figures and calculation inputs."""
    lines = []
    for line in text.splitlines():
        if any(re.fullmatch(pattern + r"[.．。]*", line.strip()) for pattern in _VISUAL_META):
            continue
        parts = []
        for part in re.split(r"\s+[·|]\s+", line):
            part = part.strip()
            if part and not any(re.fullmatch(pattern + r"[.．。]*", part) for pattern in _VISUAL_META):
                parts.append(part)
        if parts:
            lines.append(" · ".join(parts))
    return "\n".join(lines)


# A full stop before closing quotation marks/brackets is still sentence-ending
# punctuation. Match all three common full-stop characters and repeated dots.
_SENTENCE_PERIOD = re.compile(
    r"""[.．。]+(?:(["'”’」』】》〉）)\]]+)(?=\s|$)|(?=\s|$|[가-힣]))|(?<=[가-힣])[.．。]+(?=[A-Z])"""
)
_URL = re.compile(r"""https?://[^\s<>"“”'‘’」』】》〉]+""")
_DATE = re.compile(
    r"(?<!\d)\d{4}[.．][ \t]*\d{1,2}[.．][ \t]*\d{1,2}(?!\d)"
    r"(?:[.．](?=[ \t]+(?:기준|현재|발표|공개|고시|작성|변경)))?"
)


def _protect_literal_dots(text):
    """Keep URL interiors and dotted dates intact through prose formatting."""
    literals = []

    def token(value):
        literals.append(value)
        return f"\ue000{len(literals) - 1}\ue001"

    def protect_url(match):
        raw = match.group()
        # Leave prose punctuation outside the protected URL, as before.
        url = raw.rstrip(".．。!?")
        # Closing delimiters belonging to surrounding prose, not the URL.
        while url.endswith((")", "）", "]")):
            opening = {")": "(", "）": "（", "]": "["}[url[-1]]
            if url.count(url[-1]) <= url.count(opening):
                break
            url = url[:-1].rstrip(".．。!?")
        return token(url) + raw[len(url):]

    text = _URL.sub(protect_url, text)
    text = _DATE.sub(lambda match: token(match.group()), text)
    return text, literals


def has_sentence_period(text):
    """Detect full stops independently of paragraph spacing settings."""
    protected, _ = _protect_literal_dots(text)
    return bool(_SENTENCE_PERIOD.search(protected))


def mobile_text(text):
    # Protect literal dots; decimals have no sentence boundary after their dot.
    text, literals = _protect_literal_dots(text.strip())
    text = re.sub(r'(?:' + _SENTENCE_PERIOD.pattern + r')[ \t]*(?:\r?\n)?', r'\1\n', text)
    text = re.sub(r'([!?][\"\u201d\u2019]*)(?=\s|[가-힣])[ \t]*(?:\r?\n)?', r'\1\n', text)
    lines = []
    for line in text.splitlines():
        line = re.sub(r"[ \t]+", " ", line).strip()
        for i, literal in enumerate(literals):
            line = line.replace(f"\ue000{i}\ue001", literal)
        # Device layout handles visual wrapping; never insert a break by length.
        # Keeping empty lines also preserves the author's paragraph spacing.
        lines.append(line)
    return "\n".join(lines).strip()


def format_post(post, policy=None):
    post = copy.deepcopy(post)
    post["title"] = post["title"].strip().rstrip(".．。")
    for choice in post.get("editorial", {}).get("title_candidates", []):
        choice["title"] = choice["title"].strip().rstrip(".．。")
    post["thumbnail"] = mobile_text(post["thumbnail"])
    if post.get("homefeed", {}).get("opening_criterion"):
        post["homefeed"]["opening_criterion"] = mobile_text(post["homefeed"]["opening_criterion"])
    for paragraph in post["paragraphs"]:
        text = mobile_text(paragraph["text"])
        if (policy or {}).get("blank_line_between_sentences"):
            text = "\n\n".join(line.strip() for line in text.splitlines() if line.strip())
        paragraph["text"] = text
    for card in post["cards"]:
        card["title"] = card["title"].strip().rstrip(".．。")
        card["text"] = visual_text(mobile_text(card["text"]))
    if "hashtags" in post:
        post["hashtags"] = [t.strip() for t in post["hashtags"]]
    return post
