# -*- coding: utf-8 -*-
"""Exam Answer Scanner 0.6.0 USB PORTABLE OFFLINE - answer-first results view."""
from __future__ import annotations
import json, os, re, sys, time, threading, unicodedata, difflib, shutil, subprocess, itertools
from pathlib import Path
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

try:
    from PIL import Image, ImageOps, ImageEnhance, ImageFilter
    import pytesseract
except Exception:
    Image = None
    pytesseract = None

try:
    from rapidfuzz import fuzz
except Exception:
    fuzz = None

APP_DIR = Path(__file__).resolve().parent
OCR_CONFIG = APP_DIR / "ocr_config.json"
BANK_DIR = APP_DIR / "NGAN_HANG_CAU_HOI"
INBOX_DIR = APP_DIR / "ANH_CAN_QUET"
PROCESSED_DIR = APP_DIR / "DA_QUET"
for _folder in (BANK_DIR, INBOX_DIR, PROCESSED_DIR):
    _folder.mkdir(parents=True, exist_ok=True)


def load_question_banks():
    """Load JSON banks from the local bank folder only; never uses network."""
    bank = {}
    candidates = sorted(BANK_DIR.glob("*.json"))
    # Backward compatibility with the 0.3 layout.
    if not candidates and (APP_DIR / "question_bank.json").exists():
        candidates = [APP_DIR / "question_bank.json"]
    if not candidates:
        raise FileNotFoundError(
            f"Không tìm thấy ngân hàng JSON trong: {BANK_DIR}\n"
            "Hãy giữ file question_bank.json trong thư mục NGAN_HANG_CAU_HOI."
        )
    for bank_file in candidates:
        with bank_file.open("r", encoding="utf-8-sig") as f:
            data = json.load(f)
        subjects = data.get("subjects", {})
        for subject_key, questions in subjects.items():
            bank.setdefault(subject_key, {})
            for number, item in questions.items():
                bank[subject_key][str(number)] = item
    if not bank:
        raise ValueError("Các file JSON trong NGAN_HANG_CAU_HOI không chứa mục 'subjects'.")
    return bank, candidates


BANK, BANK_FILES = load_question_banks()
ALL_ITEMS = [q for group in BANK.values() for q in group.values()]

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff", ".webp"}
SUBJECT_NAMES = {
    "ctdl": "CẤU TRÚC DỮ LIỆU & GIẢI THUẬT",
    "toan_roi_rac": "TOÁN RỜI RẠC",
}

def _saved_tesseract_path():
    try:
        data = json.loads(OCR_CONFIG.read_text(encoding="utf-8"))
        value = str(data.get("tesseract_path", "")).strip().strip('"')
        return value or None
    except Exception:
        return None


def find_tesseract():
    """Find Tesseract in saved, portable, standard Windows, and PATH locations."""
    candidates = []
    # Prefer the path supplied by the portable launcher, then the copy beside this app.
    # This makes the USB package independent of drive letters and any stale saved path.
    env_path = os.environ.get("TESSERACT_PATH", "").strip().strip('"')
    if env_path:
        candidates.append(env_path)
    candidates.extend([
        str(APP_DIR / "TOOLS" / "Tesseract-OCR" / "tesseract.exe"),
        str(APP_DIR / "TOOLS" / "tesseract.exe"),
    ])
    saved = _saved_tesseract_path()
    if saved:
        candidates.append(saved)
    candidates.extend([
        r"C:\Program Files\Tesseract-OCR\tesseract.exe",
        r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe",
    ])
    for base_var in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
        base = os.environ.get(base_var)
        if base:
            candidates.append(str(Path(base) / "Tesseract-OCR" / "tesseract.exe"))
    from_path = shutil.which("tesseract") or shutil.which("tesseract.exe")
    if from_path:
        candidates.append(from_path)
    tools_dir = APP_DIR / "TOOLS"
    if tools_dir.exists():
        # Covers portable archives that add an extra version-named subfolder.
        candidates.extend(str(p) for p in tools_dir.rglob("tesseract.exe"))
    seen = set()
    for candidate in candidates:
        key = os.path.normcase(os.path.abspath(candidate))
        if key not in seen and os.path.isfile(candidate):
            return candidate
        seen.add(key)
    return None


def inspect_tesseract(executable: str):
    """Return (version_output, language_codes, diagnostic)."""
    try:
        ver = subprocess.run([executable, "--version"], capture_output=True, text=True,
                             timeout=12, errors="replace")
        if ver.returncode != 0:
            return "", set(), (ver.stderr or ver.stdout or "Không chạy được tesseract.exe").strip()
        lang = subprocess.run([executable, "--list-langs"], capture_output=True, text=True,
                              timeout=12, errors="replace")
        output = (lang.stdout or "") + "\n" + (lang.stderr or "")
        codes = set(re.findall(r"(?m)^([a-z_]{3,})\s*$", output))
        return (ver.stdout or ver.stderr or "").strip(), codes, ""
    except Exception as exc:
        return "", set(), str(exc)


TESSERACT_PATH = find_tesseract()
if pytesseract and TESSERACT_PATH:
    pytesseract.pytesseract.tesseract_cmd = TESSERACT_PATH


def ocr_image(path: str) -> str:
    if Image is None or pytesseract is None:
        raise RuntimeError("Thiếu Pillow/pytesseract. Cài các thư viện một lần rồi chạy lại.")
    if not TESSERACT_PATH:
        raise RuntimeError(
            "Không tìm thấy tesseract.exe. Bấm nút 'Thiết lập OCR...' để chọn file nếu đã cài; "
            "hoặc cài Tesseract rồi mở lại ứng dụng. Đường dẫn portable được hỗ trợ: "
            r"TOOLS\Tesseract-OCR\tesseract.exe."
        )
    with Image.open(path) as src:
        im = src.convert("RGB")
    if im.width < 1500:
        scale = min(2.2, 1500 / max(1, im.width))
        im = im.resize((int(im.width * scale), int(im.height * scale)))
    im = ImageOps.grayscale(im)
    im = ImageEnhance.Contrast(im).enhance(1.65)
    im = im.filter(ImageFilter.SHARPEN)
    try:
        available = set(pytesseract.get_languages(config=""))
    except Exception as exc:
        raise RuntimeError(f"Không chạy được Tesseract OCR: {exc}") from exc
    if {"vie", "eng"}.issubset(available):
        language = "vie+eng"
    elif "vie" in available:
        language = "vie"
    elif "eng" in available:
        language = "eng"
    else:
        raise RuntimeError("Tesseract chưa có dữ liệu ngôn ngữ vie/eng. Cài thêm language data khi có mạng.")
    # PSM 4 is usually better for a page containing several separately formatted
    # questions; PSM 6 remains a fallback for tightly packed single blocks.
    text4 = pytesseract.image_to_string(im, lang=language, config="--psm 4")
    text6 = pytesseract.image_to_string(im, lang=language, config="--psm 6")
    def _layout_quality(value: str) -> int:
        custom = len(re.findall(r"(?im)^\s*[^\r\n]{0,18}\b(?:CTDL|TOAN|TOÁN)\s*[-_–— ]\s*T\s*0*\d+", value))
        standard = len(re.findall(r"(?im)^\s*C[aâ]u\s*\d+\b", value))
        options = len(re.findall(r"(?im)^\s*[^\w]{0,3}[ABCD]\s*[.,):]", value))
        return custom * 100 + standard * 80 + options * 5 + min(len(value), 5000) // 100
    return text4 if _layout_quality(text4) >= _layout_quality(text6) else text6


def ocr_formula_options(path: str):
    """Read option-line math at higher reliability and attach it to each question.

    The standard Vietnamese OCR sometimes turns superscript ²/³ into '?'. A second
    character-whitelisted pass can distinguish O(n2) from O(n3). Its vertical line
    positions are aligned with the normal OCR question headings, so choices remain
    attached to the correct CTDL-Txx / TOAN-Txx segment.
    """
    if Image is None or pytesseract is None or not TESSERACT_PATH:
        return {}
    try:
        with Image.open(path) as src:
            im = src.convert("RGB")
        if im.width < 1500:
            scale = min(3.0, 1500 / max(1, im.width))
            im = im.resize((int(im.width * scale), int(im.height * scale)))
        im = ImageOps.grayscale(im)
        im = ImageEnhance.Contrast(im).enhance(1.65)
        im = im.filter(ImageFilter.SHARPEN)

        output_type = getattr(pytesseract, "Output", None)
        if output_type is None:
            return {}
        try:
            available = set(pytesseract.get_languages(config=""))
        except Exception:
            available = set()
        if {"vie", "eng"}.issubset(available):
            ocr_language = "vie+eng"
        elif "vie" in available:
            ocr_language = "vie"
        else:
            ocr_language = "eng"
        main_data = pytesseract.image_to_data(
            im, lang=ocr_language, config="--psm 4", output_type=output_type.DICT
        )
        formula_data = pytesseract.image_to_data(
            im, lang="eng",
            config="--psm 6 -c tessedit_char_whitelist=ABCDO()nlog123",
            output_type=output_type.DICT,
        )

        def lines_from_data(data):
            grouped = {}
            for i, token in enumerate(data.get("text", [])):
                token = (token or "").strip()
                if not token:
                    continue
                key = (data["block_num"][i], data["par_num"][i], data["line_num"][i])
                grouped.setdefault(key, []).append((
                    data["left"][i], data["top"][i], data["width"][i], data["height"][i], token
                ))
            result = []
            for words in grouped.values():
                words.sort(key=lambda x: x[0])
                text_line = " ".join(w[4] for w in words)
                y0 = min(w[1] for w in words)
                y1 = max(w[1] + w[3] for w in words)
                result.append((y0, y1, text_line))
            return sorted(result, key=lambda x: x[0])

        main_lines = lines_from_data(main_data)
        formula_lines = lines_from_data(formula_data)
        headings = []
        custom_re = re.compile(r"(?i)\b(CTDL|TOAN|TOÁN)\s*[-_–— ]\s*T\s*0*(\d+)\b")
        standard_re = re.compile(r"(?i)\bC[aâ]u\s*(\d{1,3})\b")
        for y0, y1, line in main_lines:
            custom = custom_re.search(line)
            if custom:
                subject = custom.group(1).upper()
                label = f"{subject}-T{int(custom.group(2)):02d}"
                headings.append((y0, label))
                continue
            standard = standard_re.search(line)
            if standard:
                headings.append((y0, f"QUESTION-{int(standard.group(1))}"))

        if not headings:
            return {}
        headings.sort(key=lambda x: x[0])
        results = {}
        for index, (y0, label) in enumerate(headings):
            y_end = headings[index + 1][0] if index + 1 < len(headings) else im.height + 1
            values = []
            for fy0, _fy1, line in formula_lines:
                if not (y0 < fy0 < y_end):
                    continue
                match = re.match(r"(?i)^\s*([ABCD])\s*[O0]\s*\(([^)]*)\)", line)
                if match:
                    values.append("O(" + match.group(2).replace(" ", "") + ")")
            if len(values) >= 3:
                results[label] = values[:4]
        return results
    except Exception:
        # Supplemental math OCR must never stop the normal text OCR pipeline.
        return {}


def norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", str(s or ""))
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    s = s.lower().replace("đ", "d")
    s = re.sub(r"[^a-z0-9]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def similarity(a: str, b: str) -> float:
    a, b = norm(a), norm(b)
    if not a or not b:
        return 0.0
    if fuzz:
        # Token-set matching survives line wraps and imperfect OCR ordering.
        ts = fuzz.token_set_ratio(a, b)
        pr = fuzz.partial_ratio(a, b)
        wr = fuzz.WRatio(a, b)
        return 0.45 * ts + 0.30 * pr + 0.25 * wr
    seq = difflib.SequenceMatcher(None, a, b).ratio() * 100
    at, bt = set(a.split()), set(b.split())
    tok = 100 * len(at & bt) / max(1, len(at | bt))
    return 0.65 * tok + 0.35 * seq


def _strip_option_marker(line: str) -> str:
    """Remove ordinary and commonly confused OCR option labels at line start."""
    value = line.strip()
    patterns = [
        r"^[\s'\"`‘’“”()\[\]{}.,;:!?|]*[1P]?\s*A\s*[.,):\]]\s*",
        r"^[\s'\"`‘’“”()\[\]{}.,;:!?|]*[1P]?\s*B\s*[.,):\]]\s*",
        r"^[\s'\"`‘’“”()\[\]{}.,;:!?|]*[1P]?\s*C\s*[.,):\]]\s*",
        r"^[\s'\"`‘’“”()\[\]{}.,;:!?|]*[1P]?\s*D\s*[.,):\]]\s*",
        r"^[\s'\"`‘’“”()\[\]{}.,;:!?|]*[51©€]\s*[.,):\]]\s*",
    ]
    for pattern in patterns:
        changed = re.sub(pattern, "", value, count=1, flags=re.IGNORECASE)
        if changed != value:
            return changed.strip()
    # One frequent OCR shape: C00) for C. O(1).
    if re.match(r"(?i)^C0{1,2}\)", value):
        return re.sub(r"(?i)^C", "", value, count=1).strip()
    return value


def _option_marker(line: str) -> bool:
    value = line.strip()
    return bool(re.match(
        r"^[\s'\"`‘’“”()\[\]{}.,;:!?|]*(?:[1P]?\s*[ABCD]|[51©€])\s*[.,):\]]",
        value, flags=re.IGNORECASE
    ))


def split_question_stem_and_options(segment: str):
    """Split one labelled question into its stem and up to four ordered choices.

    Test sheets may use labels such as CTDL-T01 instead of 'Câu 1'. Their choices
    are deliberately shuffled, so preserving top-to-bottom A/B/C/D order matters.
    """
    lines = [re.sub(r"\s+", " ", x).strip() for x in (segment or "").splitlines() if x.strip()]
    if not lines:
        return "", []
    # Remove the test-id prefix from the first line, e.g. '(CTDL-T01 | ...'.
    lines[0] = re.sub(r"^.*?\|\s*", "", lines[0])
    option_start = None
    for index, line in enumerate(lines):
        if index == 0 and not _option_marker(line):
            continue
        if _option_marker(line):
            option_start = index
            break
    if option_start is None:
        return " ".join(lines), []

    stem = " ".join(lines[:option_start]).strip()
    raw_options = lines[option_start:]
    options = []
    for line in raw_options:
        cleaned = _strip_option_marker(line)
        if cleaned:
            options.append(cleaned)
        if len(options) == 4:
            break
    return stem, options if len(options) >= 3 else []


def extract_question_segments(text: str):
    """Split a screenshot into independent question blocks.

    Supports both the bank's normal 'Câu 12' numbering and test labels such as
    CTDL-T01 / TOAN-T02. The latter are identifiers only, never bank question #s.
    """
    source = text or ""
    custom_pat = re.compile(
        r"(?im)^\s*[^\r\n]{0,18}?\b(CTDL|TOAN|TOÁN)\s*[-_–— ]\s*T\s*0*(\d+)\b"
    )
    custom = list(custom_pat.finditer(source))
    if custom:
        out = []
        for i, match in enumerate(custom):
            begin = match.start()
            finish = custom[i + 1].start() if i + 1 < len(custom) else len(source)
            tag = match.group(1).upper()
            hint = "ctdl" if tag == "CTDL" else "toan_roi_rac"
            out.append({
                "label_number": None,
                "label_id": f"{tag}-T{int(match.group(2)):02d}",
                "subject_hint": hint,
                "query": source[begin:finish].strip(),
            })
        return out

    standard_pat = re.compile(r"(?i)(?:^|[\n\r])\s*(?:c[aâ]u|question)\s*[:#.]?\s*(\d{1,3})\b")
    matches = list(standard_pat.finditer(source))
    if not matches:
        return [{"label_number": None, "label_id": None, "subject_hint": None, "query": source.strip()}]
    out = []
    for i, match in enumerate(matches):
        begin = match.start()
        finish = matches[i + 1].start() if i + 1 < len(matches) else len(source)
        out.append({
            "label_number": int(match.group(1)),
            "label_id": None,
            "subject_hint": None,
            "query": source[begin:finish].strip(),
        })
    return out


def record_text(item: dict) -> str:
    opts = item.get("options") or {}
    opt_text = " ".join(f"{k} {v}" for k, v in opts.items())
    return f"{item.get('question','')} {opt_text}"


def _math_option_signature(value: str) -> str:
    """Canonicalize common Big-O OCR variants without treating prose as formulae."""
    raw = unicodedata.normalize("NFKC", str(value or "")).lower()
    raw = raw.replace("²", "2").replace("³", "3")
    raw = raw.replace("0(", "o(").replace("10g", "log").replace("l0g", "log").replace("1og", "log")
    compact = re.sub(r"\s+", "", raw)
    compact = re.sub(r"[^a-z0-9^*!?'()]", "", compact)
    if not (compact.startswith(("o(", "0(", "ofa", "oflog", "00)"))):
        return ""
    if "log" in compact:
        if "nlog" in compact or ("logn" in compact and compact.count("n") > 1):
            return "onlogn"
        return "ologn"
    if "n" in compact:
        if re.search(r"n\?", compact):
            return "on?"
        if re.search(r"n(?:2|8|\*|!|\^2)", compact):
            return "on2"
        if re.search(r"n(?:3|\^3|')", compact):
            return "on3"
        return "on"
    # OCR sometimes drops n from O(n^2), leaving O(8), or prints C. O(1) as C00).
    if re.search(r"o\(?8\)?", compact):
        return "on2"
    if re.search(r"00\)|o\(?1\)?|\(1\)", compact):
        return "o1"
    return ""


def _expanded_option_text(value: str) -> str:
    value = norm(value)
    # Equivalent wording used in the test sheet and the answer bank.
    if "can tren" in value or "khong chay qua" in value or "gioi han toi da" in value:
        value += " can tren gioi han toi da thoi gian khong vuot qua"
    if "tang cham nhat" in value or "nho nhat khi n rat lon" in value:
        value += " do phuc tap toc do tang truong nho nhat"
    return value


def option_similarity(a: str, b: str) -> float:
    sig_a, sig_b = _math_option_signature(a), _math_option_signature(b)
    if sig_a and sig_b:
        if sig_a == sig_b:
            return 100.0
        if "on?" in {sig_a, sig_b} and {sig_a, sig_b}.issubset({"on?", "on2", "on3"}):
            return 68.0  # OCR found n but could not read its superscript reliably.
        return 0.0
    if bool(sig_a) != bool(sig_b):
        return 5.0
    na, nb = _expanded_option_text(a), _expanded_option_text(b)
    if not na or not nb:
        return 0.0
    if fuzz:
        return 0.55 * fuzz.token_set_ratio(na, nb) + 0.45 * fuzz.WRatio(na, nb)
    return 100 * difflib.SequenceMatcher(None, na, nb).ratio()


def option_set_similarity(image_options, bank_options) -> float:
    """Order-independent choice similarity; permits OCR to lose one choice."""
    image_options = [str(x) for x in (image_options or []) if str(x).strip()]
    bank_values = [str(x) for x in (bank_options or {}).values() if str(x).strip()]
    count = min(len(image_options), len(bank_values))
    if count < 3:
        return 0.0
    image_options = image_options[:count]
    best = 0.0
    for perm in itertools.permutations(bank_values, count):
        score = sum(option_similarity(a, b) for a, b in zip(image_options, perm)) / count
        best = max(best, score)
    return best


def _question_feature_boost(stem: str, item: dict) -> float:
    """Small domain-specific boosts disambiguate paraphrased but related questions."""
    q = norm(stem)
    bank_q = norm(item.get("question", ""))
    boost = 0.0
    # User asks which asymptotic class grows most slowly.
    if "tang cham nhat" in q or "toc do tang cham nhat" in q:
        # The closest source formulation asks which time-complexity class is best.
        if "do phuc tap nao tot nhat" in bank_q:
            boost += 12.0
        elif "do phuc tap nho nhat" in bank_q or "nho nhat khi n rat lon" in bank_q:
            boost += 1.0
    # A purpose/benefit question about considering the worst case is not a definition question.
    if ("giup ta dieu gi" in q or "chu yeu giup" in q or "muc dich" in q) and (
        "vi sao" in bank_q or "tai sao" in bank_q
    ) and "worst case" in bank_q:
        boost += 14.0
    # Triangular nested loops: the inner index ends at the outer index.
    if ("j chay tu 1 den i" in q or ("j chay tu 1 den" in q and "voi moi i" in q and "vong lap" in q)):
        if "j <= i" in item.get("question", "") or "j = 1; j <= i" in item.get("question", ""):
            boost += 20.0
    # Both nested loops perform n iterations.
    if "vong lap ngoai" in q and "vong lap ben trong" in q and "n luot" in q:
        if ("hai vong lap long nhau" in bank_q or "2 vong lap long nhau" in bank_q) and (
            "toan bo mang" in bank_q or "moi vong chay n lan" in bank_q
        ):
            boost += 12.0
        elif "j <= n" in item.get("question", ""):
            boost += 8.0
    # Binary-search growth-rate questions should not be confused with linear-search questions.
    if "tim kiem nhi phan" in q or "binary search" in q:
        if "binary search" in bank_q or "tim kiem nhi phan" in bank_q:
            boost += 6.0
    return boost


def merge_option_sources(primary_options, supplemental_options):
    """Prefer the clearer of normal OCR and formula-only OCR per choice position."""
    primary = list(primary_options or [])
    supplemental = list(supplemental_options or [])
    if not supplemental:
        return primary
    if not primary:
        return supplemental[:4]
    merged = []
    for index in range(max(len(primary), len(supplemental))):
        p = primary[index] if index < len(primary) else ""
        s = supplemental[index] if index < len(supplemental) else ""
        ps, ss = _math_option_signature(p), _math_option_signature(s)
        if not p:
            merged.append(s)
        elif not s:
            merged.append(p)
        elif ps == "on?" and ss in {"on2", "on3"}:
            merged.append(s)
        elif ps == "on?" and ss == "on":
            merged.append(p)
        elif ps and not ss:
            merged.append(p)
        elif ss and not ps:
            merged.append(s)
        else:
            merged.append(s if len(norm(s)) > len(norm(p)) else p)
    return merged[:4]


def infer_complexity_choice(stem: str, image_options):
    """Derive the choice directly when the stem asks for the slowest/fastest growth.

    This matters when a rewritten test introduces a new option not present in the
    original bank, e.g. O(1) added to a question whose source bank only listed O(log n)
    as the smallest available option.
    """
    q = norm(stem)
    if not image_options:
        return None
    asks_slowest = any(term in q for term in (
        "tang cham nhat", "toc do tang cham nhat", "do phuc tap nho nhat", "tang truong cham nhat"
    ))
    asks_fastest = any(term in q for term in (
        "tang nhanh nhat", "toc do tang nhanh nhat", "do phuc tap lon nhat"
    ))
    if not (asks_slowest or asks_fastest):
        return None
    order = {"o1": 0, "ologn": 1, "on": 2, "onlogn": 3, "on2": 4, "on3": 5}
    ranked = []
    for index, option in enumerate(image_options[:4]):
        signature = _math_option_signature(option)
        if signature in order:
            ranked.append((order[signature], index))
    if not ranked:
        return None
    best_rank = min(x[0] for x in ranked) if asks_slowest else max(x[0] for x in ranked)
    winners = [index for rank, index in ranked if rank == best_rank]
    if len(winners) == 1:
        return chr(65 + winners[0])
    return None


def find_matches(text: str, forced_subject: str | None = None, limit: int = 4, supplemental_options=None):
    segments = extract_question_segments(text)
    results = []
    for segment_info in segments:
        query = segment_info["query"]
        stem, image_options = split_question_stem_and_options(query)
        supplemental_options = supplemental_options or {}
        supplement_key = segment_info.get("label_id")
        if supplement_key is None and segment_info.get("label_number") is not None:
            supplement_key = f"QUESTION-{segment_info['label_number']}"
        formula_choices = supplemental_options.get(supplement_key, [])
        if len(formula_choices) >= 3:
            image_options = merge_option_sources(image_options, formula_choices)
        # A custom test label provides a reliable subject hint when the UI is in auto mode.
        subject_key = forced_subject or segment_info.get("subject_hint")
        candidates = ALL_ITEMS if not subject_key else list(BANK.get(subject_key, {}).values())
        scored = []
        for item in candidates:
            question_score = similarity(stem or query, item.get("question", ""))
            bank_options = item.get("options") or {}
            opt_score = option_set_similarity(image_options, bank_options) if image_options and bank_options else 0.0
            if image_options and bank_options:
                score = 0.62 * question_score + 0.38 * opt_score
            else:
                score = question_score
            score += _question_feature_boost(stem or query, item)
            # Normal numbered questions keep a modest number hint, never a dominant one.
            label_num = segment_info.get("label_number")
            if label_num is not None and str(item.get("number")) == str(label_num):
                score += 3.0
            scored.append((min(100.0, score), item))
        scored.sort(key=lambda x: x[0], reverse=True)
        if scored:
            results.append({
                "label_number": segment_info.get("label_number"),
                "label_id": segment_info.get("label_id"),
                "query": query,
                "stem": stem,
                "image_options": image_options,
                "matches": scored[:limit],
            })
    # OCR layout modes can occasionally repeat a heading. A custom test label is
    # unique within one page, so keep only the strongest/best-populated segment for it.
    deduped = {}
    for group in results:
        label_id = group.get("label_id")
        if label_id:
            key = ("label", label_id)
        elif group.get("label_number") is not None:
            key = ("number", group.get("label_number"), norm(group.get("query", "")))
        else:
            key = ("text", norm(group.get("query", "")))
        quality = (
            group["matches"][0][0] if group.get("matches") else 0.0,
            len(group.get("image_options") or []),
            len(group.get("query", "")),
        )
        previous = deduped.get(key)
        if previous is None or quality > previous[0]:
            deduped[key] = (quality, group)
    return [entry[1] for entry in deduped.values()]


def parse_options(text: str):
    """Return ordered OCR choices under A/B/C/D, tolerating imperfect option labels."""
    _stem, values = split_question_stem_and_options(text)
    return {chr(65 + i): value for i, value in enumerate(values[:4])} if len(values) >= 3 else {}


def remap_answer_letter(item: dict, ocr_text: str, image_options=None):
    """Map the bank's correct choice text to its position in the photographed sheet."""
    answer = str(item.get("answer", "")).strip().upper().rstrip("*")
    opts = item.get("options") or {}
    if answer not in "ABCD" or len(answer) != 1 or not opts.get(answer):
        return None
    parsed = ({chr(65 + i): value for i, value in enumerate(image_options[:4])}
              if image_options and len(image_options) >= 3 else parse_options(ocr_text))
    if len(parsed) < 3:
        return None
    correct_text = opts[answer]
    ranked = sorted(
        ((option_similarity(correct_text, value), letter) for letter, value in parsed.items()),
        reverse=True,
    )
    if not ranked:
        return None
    best_score, letter = ranked[0]
    second_score = ranked[1][0] if len(ranked) > 1 else 0.0
    # Textual choices may be paraphrased; math-expression matches are exact after normalization.
    if best_score >= 55 and best_score - second_score >= 3:
        return {"letter": letter, "score": best_score}
    return None


class App:
    MIN_MATCH_SCORE = 70.0

    def __init__(self, root):
        self.root = root
        root.title("Exam Answer Scanner 0.6.2 USB PORTABLE OFFLINE • MATCH FIX")
        root.geometry("1180x790")
        root.minsize(920, 650)
        self.files = []
        self.folder = tk.StringVar(value=str(INBOX_DIR))
        self.subject = tk.StringVar(value="Tự nhận diện")
        self.manual_num = tk.StringVar()
        if Image is None or pytesseract is None:
            initial_status = f"OFFLINE • Đã nạp {len(ALL_ITEMS)} câu • Thiếu thư viện Python OCR"
        elif not TESSERACT_PATH:
            initial_status = f"OFFLINE • Đã nạp {len(ALL_ITEMS)} câu • Chưa tìm thấy Tesseract OCR"
        else:
            initial_status = f"OFFLINE • Đã nạp {len(ALL_ITEMS)} câu • OCR cục bộ sẵn sàng"
        self.status = tk.StringVar(value=initial_status)
        self.watch_on = False
        self.watch_seen = {}
        self.busy = False
        self.queue = []
        self.queue_lock = threading.Lock()
        self.has_displayed_match = False
        self.build()

    def build(self):
        style = ttk.Style()
        try:
            style.theme_use("vista")
        except Exception:
            pass
        top = ttk.Frame(self.root, padding=(14, 12, 14, 7))
        top.pack(fill="x")
        ttk.Label(top, text="EXAM ANSWER SCANNER 0.6.2 USB PORTABLE OFFLINE",
                  font=("Segoe UI", 20, "bold")).pack(anchor="w")
        ttk.Label(top, text="CHẠY CỤC BỘ • Không gửi ảnh lên mạng • OCR + đối chiếu với ngân hàng đặt cùng thư mục",
                  foreground="#555").pack(anchor="w", pady=(2, 0))

        src = ttk.LabelFrame(self.root, text="Nguồn ảnh", padding=10)
        src.pack(fill="x", padx=14, pady=6)
        r1 = ttk.Frame(src)
        r1.pack(fill="x")
        ttk.Button(r1, text="Chọn ảnh...", command=self.pick_files).pack(side="left", padx=(0, 6))
        ttk.Button(r1, text="Chọn thư mục...", command=self.pick_folder).pack(side="left", padx=6)
        ttk.Entry(r1, textvariable=self.folder).pack(side="left", fill="x", expand=True, padx=6)
        ttk.Button(r1, text="Quét thư mục", command=self.scan_folder).pack(side="left", padx=5)
        self.watch_btn = ttk.Button(r1, text="Theo dõi thư mục: TẮT", command=self.toggle_watch)
        self.watch_btn.pack(side="left", padx=(6, 0))
        ttk.Button(r1, text="Thiết lập OCR...", command=self.configure_tesseract).pack(side="left", padx=(8, 0))
        self.file_label = ttk.Label(src, text="Chưa chọn ảnh", foreground="#666")
        self.file_label.pack(anchor="w", pady=(7, 0))

        r2 = ttk.Frame(self.root, padding=(14, 3, 14, 5))
        r2.pack(fill="x")
        ttk.Label(r2, text="Môn:").pack(side="left")
        ttk.Combobox(r2, textvariable=self.subject, state="readonly", width=31,
                     values=["Tự nhận diện", "Cấu trúc dữ liệu và giải thuật", "Toán rời rạc"]).pack(side="left", padx=7)
        ttk.Label(r2, text="Tra theo số câu:").pack(side="left", padx=(18, 4))
        ttk.Entry(r2, textvariable=self.manual_num, width=8).pack(side="left")
        ttk.Button(r2, text="Tra cứu", command=self.lookup_manual).pack(side="left", padx=6)
        ttk.Button(r2, text="QUÉT & ĐỐI CHIẾU", command=self.start_scan).pack(side="right")

        # New answer-first panel sits directly above the two original OCR/matching panels.
        answer_frame = ttk.LabelFrame(self.root, text="ĐÁP ÁN ĐÚNG TRÊN ẢNH ĐÃ ĐỐI CHIẾU", padding=8)
        answer_frame.pack(fill="x", padx=14, pady=(3, 5))
        answer_body = ttk.Frame(answer_frame)
        answer_body.pack(fill="both", expand=True)
        self.answers = tk.Text(answer_body, wrap="word", height=4, font=("Segoe UI", 12, "bold"),
                               undo=False, relief="flat", background="#f2f8f2")
        answer_scroll = ttk.Scrollbar(answer_body, orient="vertical", command=self.answers.yview)
        self.answers.configure(yscrollcommand=answer_scroll.set)
        self.answers.pack(side="left", fill="both", expand=True)
        answer_scroll.pack(side="right", fill="y")
        self.answers.tag_configure("file", font=("Segoe UI", 9, "bold"), foreground="#52616b")
        self.answers.tag_configure("answer", font=("Segoe UI", 13, "bold"), foreground="#146c37")
        self.answers.tag_configure("note", font=("Segoe UI", 9), foreground="#8a5a12")
        self.answers.tag_configure("empty", font=("Segoe UI", 10), foreground="#666")
        self.answers.insert("end", "Sau khi đối chiếu, đáp án tìm được trên từng ảnh sẽ hiển thị tại đây.\n", "empty")

        body = ttk.Panedwindow(self.root, orient="horizontal")
        body.pack(fill="both", expand=True, padx=14, pady=7)
        left = ttk.LabelFrame(body, text="Nội dung OCR (chỉ ảnh có đối chiếu)", padding=8)
        right = ttk.LabelFrame(body, text="Chi tiết đối chiếu", padding=8)
        body.add(left, weight=1)
        body.add(right, weight=1)
        self.ocr = tk.Text(left, wrap="word", font=("Consolas", 9), undo=False)
        self.ocr.pack(fill="both", expand=True)
        self.results = tk.Text(right, wrap="word", font=("Segoe UI", 10), undo=False)
        self.results.pack(fill="both", expand=True)

        bottom = ttk.Frame(self.root, padding=(14, 4, 14, 10))
        bottom.pack(fill="x")
        ttk.Label(bottom, textvariable=self.status).pack(side="left")
        ttk.Button(bottom, text="Xóa kết quả", command=self.clear).pack(side="right")
        ttk.Label(self.root,
                  text=(f"CHẾ ĐỘ OFFLINE: Không gọi API/không cần Internet khi quét. Ngân hàng: {BANK_DIR} | "
                        f"Thư mục ảnh mặc định: {INBOX_DIR}. Mức khớp là độ tương đồng OCR, không phải xác suất đúng."),
                  foreground="#24613b", padding=(14, 0, 14, 4), wraplength=1120).pack(anchor="w")
        ttk.Label(self.root,
                  text="Chữ cái đáp án bám theo thứ tự phương án trong đề; chỉ tự đổi chữ cái khi đối chiếu được nội dung phương án trên ảnh.",
                  foreground="#875313", padding=(14, 0, 14, 10), wraplength=1120).pack(anchor="w")

    def configure_tesseract(self):
        """Let the user point to tesseract.exe and persist the path locally."""
        global TESSERACT_PATH
        initial = str(Path(TESSERACT_PATH).parent) if TESSERACT_PATH else str(APP_DIR / "TOOLS")
        chosen = filedialog.askopenfilename(
            title="Chọn tesseract.exe",
            initialdir=initial if Path(initial).exists() else str(APP_DIR),
            filetypes=[("Tesseract OCR", "tesseract.exe"), ("Executable", "*.exe"), ("Tất cả", "*.*")],
        )
        if not chosen:
            return
        version, languages, error = inspect_tesseract(chosen)
        if error:
            messagebox.showerror("Không chạy được Tesseract", f"Không thể chạy file đã chọn:\n{chosen}\n\n{error}")
            return
        TESSERACT_PATH = chosen
        if pytesseract:
            pytesseract.pytesseract.tesseract_cmd = chosen
        try:
            OCR_CONFIG.write_text(json.dumps({"tesseract_path": chosen}, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception as exc:
            messagebox.showwarning("Không lưu được cấu hình", f"Đã chọn Tesseract nhưng không lưu được đường dẫn:\n{exc}")
        missing = sorted({"vie", "eng"} - languages)
        if missing:
            self.status.set("Đã tìm thấy Tesseract • Thiếu dữ liệu: " + ", ".join(missing))
            messagebox.showwarning(
                "Tesseract còn thiếu ngôn ngữ",
                f"Đã tìm thấy: {chosen}\n{version}\n\n"
                f"Ngôn ngữ đang có: {', '.join(sorted(languages)) or 'không đọc được'}\n"
                f"Còn thiếu: {', '.join(missing)}\n\n"
                "Hãy cài/copy các tệp .traineddata còn thiếu vào thư mục tessdata của Tesseract. "
                "Với ứng dụng này cần tối thiểu vie.traineddata và eng.traineddata.\n"
                "Đóng rồi mở lại ứng dụng sau khi bổ sung dữ liệu."
            )
        else:
            self.status.set("OCR cục bộ sẵn sàng • Đã tìm thấy vie + eng")
            messagebox.showinfo("Thiết lập OCR thành công", f"Tesseract đã sẵn sàng.\n\n{chosen}\n{version}\n\nNgôn ngữ: vie + eng. Có thể tắt Internet và quét ảnh.")

    def key_for_subject(self):
        v = self.subject.get()
        if v == "Cấu trúc dữ liệu và giải thuật":
            return "ctdl"
        if v == "Toán rời rạc":
            return "toan_roi_rac"
        return None

    def pick_files(self):
        fs = filedialog.askopenfilenames(
            title="Chọn ảnh đề",
            filetypes=[("Ảnh", "*.png *.jpg *.jpeg *.bmp *.tif *.tiff *.webp"), ("Tất cả", "*.*")]
        )
        if fs:
            self.files = list(fs)
            self.file_label.config(text=f"Đã chọn {len(self.files)} ảnh • chỉ hiện ảnh có dữ liệu đối chiếu")

    def pick_folder(self):
        p = filedialog.askdirectory(title="Chọn thư mục ảnh chụp")
        if p:
            self.folder.set(p)
            self.scan_folder()

    def list_images(self, folder):
        p = Path(folder).expanduser()
        if not p.exists() or not p.is_dir():
            return []
        return sorted(str(x) for x in p.rglob("*") if x.is_file() and x.suffix.lower() in IMAGE_EXTS)

    def scan_folder(self):
        fs = self.list_images(self.folder.get())
        if not Path(self.folder.get()).expanduser().exists():
            messagebox.showwarning("Không tìm thấy thư mục", "Thư mục chưa tồn tại. Hãy chọn lại thư mục ảnh.")
            return
        self.files = fs
        self.file_label.config(text=f"Có {len(fs)} ảnh nguồn • kết quả chỉ hiện ảnh có dữ liệu đối chiếu")
        self.status.set(f"Sẵn sàng quét {len(fs)} ảnh nguồn")

    def toggle_watch(self):
        if not self.watch_on:
            p = Path(self.folder.get()).expanduser()
            if not p.exists() or not p.is_dir():
                messagebox.showwarning("Chưa có thư mục", "Hãy chọn thư mục ảnh chụp hợp lệ trước.")
                return
            # Existing images are not reprocessed; use Quét thư mục to process them.
            self.watch_seen = {f: os.path.getmtime(f) for f in self.list_images(p)}
            self.watch_on = True
            self.watch_btn.config(text="Dừng theo dõi")
            self.status.set("Đang theo dõi ảnh mới trong thư mục...")
            self.root.after(2500, self.watch_tick)
        else:
            self.watch_on = False
            self.watch_btn.config(text="Theo dõi thư mục: TẮT")
            self.status.set("Đã dừng theo dõi thư mục")

    def watch_tick(self):
        if not self.watch_on:
            return
        new_files = []
        for f in self.list_images(self.folder.get()):
            try:
                mt = os.path.getmtime(f)
            except OSError:
                continue
            if f not in self.watch_seen or mt > self.watch_seen[f]:
                self.watch_seen[f] = mt
                new_files.append(f)
        if new_files:
            self.file_label.config(text=f"Phát hiện {len(new_files)} ảnh mới/thay đổi • sẽ chỉ hiện ảnh đối chiếu được")
            self.enqueue(new_files)
        self.root.after(2500, self.watch_tick)

    def enqueue(self, files):
        selected_key = self.key_for_subject()  # Read Tk variables on the UI thread only.
        start_worker = False
        with self.queue_lock:
            self.queue.extend((f, selected_key) for f in files)
            if not self.busy:
                self.busy = True
                start_worker = True
        if start_worker:
            threading.Thread(target=self.worker, daemon=True).start()

    def start_scan(self):
        if not self.files:
            self.scan_folder()
        if not self.files:
            messagebox.showinfo("Chưa có ảnh", "Hãy chọn ảnh hoặc thư mục ảnh trước.")
            return
        # New scan results append to existing panes, like the previous version.
        self.status.set(f"Đang đối chiếu {len(self.files)} ảnh nguồn...")
        self.enqueue(list(self.files))

    def group_has_match(self, group):
        matches = group.get("matches") or []
        if not matches or matches[0][0] < self.MIN_MATCH_SCORE:
            return False
        if len(matches) < 2:
            return True
        top_score, top_item = matches[0]
        second_score, second_item = matches[1]
        if top_score - second_score >= 2.5:
            return True
        # Duplicate bank questions may phrase the same answer differently. Keep the
        # match when both candidates point to the same correct answer content.
        def answer_content(item):
            raw = str(item.get("answer", "")).strip().upper().rstrip("*")
            option = (item.get("options") or {}).get(raw, "")
            return _math_option_signature(option) or norm(option or raw)
        a, b = answer_content(top_item), answer_content(second_item)
        return bool(a and b and (a == b or similarity(a, b) >= 92))

    def worker(self):
        done = matched_files = skipped_files = errors = 0
        first_error = ""
        while True:
            with self.queue_lock:
                if not self.queue:
                    self.busy = False
                    break
                path, subject_key = self.queue.pop(0)
            try:
                txt = ocr_image(path)
                formula_options = ocr_formula_options(path)
                groups = find_matches(txt, subject_key, supplemental_options=formula_options)
                # Only enqueue/display image results with at least one bank match.
                valid_groups = [g for g in groups if self.group_has_match(g)]
                if valid_groups:
                    matched_files += 1
                    self.root.after(0, lambda p=path, t=txt, gs=valid_groups: self.show_result(p, t, gs))
                else:
                    skipped_files += 1
            except Exception as exc:
                errors += 1
                if not first_error:
                    first_error = str(exc)
            done += 1
            self.root.after(0, lambda d=done, m=matched_files, s=skipped_files, e=errors:
                            self.status.set(f"Đang xử lý {d} ảnh • {m} ảnh có đối chiếu • {s} ảnh không khớp • {e} lỗi OCR"))
        summary = (f"Hoàn tất: {done} ảnh đã quét • {matched_files} ảnh có dữ liệu đối chiếu • "
                   f"{skipped_files} ảnh không khớp • {errors} lỗi OCR")
        if matched_files == 0 and first_error:
            summary += f" • Lỗi đầu tiên: {first_error[:160]}"
        self.root.after(0, lambda message=summary: self.status.set(message))

    def answer_text_for_item(self, item, ocr_text="", image_options=None):
        """Return the answer letter on the photographed sheet, not the bank's old letter."""
        raw = str(item.get("answer", "Không có dữ liệu đáp án")).strip()
        m = re.fullmatch(r"([ABCD])\*?", raw.upper())
        if m:
            original_letter = m.group(1)
            # image_options is already extracted per question by find_matches. Fall back
            # to parsing the segment when this method is used by manual lookup/older callers.
            parsed_choices = (
                {chr(65 + i): str(value) for i, value in enumerate(image_options[:4])}
                if image_options and len(image_options) >= 3 else parse_options(ocr_text)
            )
            option_values = list(parsed_choices.values())
            stem, _unused_options = split_question_stem_and_options(ocr_text)
            # Some rewritten questions introduce a new valid option not present in the
            # original bank (e.g. O(1) added to a growth-rate comparison). Derive its
            # position from the wording + the choices visible in the screenshot.
            inferred = infer_complexity_choice(stem or ocr_text, option_values)
            mapped = remap_answer_letter(item, ocr_text, image_options=image_options)

            if inferred:
                display_letter = inferred
            elif mapped:
                display_letter = mapped["letter"]
            elif len(parsed_choices) >= 3:
                display_letter = "? (chưa xác định được chữ cái phương án)"
            else:
                display_letter = original_letter
            if raw.endswith("*") and display_letter in "ABCD":
                display_letter += "*"
            return display_letter
        return raw


    def add_item_result(self, item, score, ocr_text, label_num=None):
        subj = SUBJECT_NAMES[item["subject"]]
        ans = str(item.get("answer", "Không có dữ liệu đáp án")).strip()
        has_warning = ("*" in ans) or ("Không có đáp án đúng" in ans) or (not item.get("options") and item["subject"] == "toan_roi_rac")
        if score >= 78:
            level = "CAO"
        elif score >= 62:
            level = "TRUNG BÌNH"
        else:
            level = "THẤP – CẦN KIỂM TRA"
        self.results.insert("end", f"\n{'='*68}\n{subj} • CÂU {item['number']}\n")
        self.results.insert("end", f"Mức khớp văn bản: {score:.1f}/100 ({level})\n")
        if label_num is not None and label_num != item["number"]:
            self.results.insert("end", f"Số câu OCR đọc được: {label_num} • Kết quả tốt nhất theo nội dung là câu {item['number']}\n")
        if has_warning:
            self.results.insert("end", "CẢNH BÁO: câu này có ghi chú, dạng đáp án đặc biệt hoặc cần kiểm tra phương án.\n")
        q = item.get("question", "").strip()
        if q:
            self.results.insert("end", f"\nNội dung câu hỏi khớp trong ngân hàng:\n{q[:1100]}{'...' if len(q)>1100 else ''}\n")
        exp = item.get("explanation", "").strip()
        # The answer letter is already shown in the answer-first panel. Remove a repeated
        # leading "Câu n. Đáp án: X." from the explanation while retaining the reasoning.
        exp = re.sub(
            rf"^\s*Câu\s*{re.escape(str(item['number']))}\s*[.:]\s*Đáp án\s*:\s*[ABCD]\*?\s*[.:-]?\s*",
            "", exp, count=1, flags=re.IGNORECASE
        )
        if exp:
            self.results.insert("end", f"\nGiải thích/ghi chú:\n{exp[:1600]}{'...' if len(exp)>1600 else ''}\n")
        else:
            self.results.insert("end", "\nTài liệu lời giải không có giải thích riêng cho câu này.\n")

    def show_result(self, path, txt, groups):
        valid_groups = [g for g in groups if self.group_has_match(g)]
        # Defensive filter: unmatched/irrelevant images never occupy the visible result panes.
        if not valid_groups:
            return
        # Avoid duplicated answer rows if OCR has emitted the same test identifier twice.
        unique_groups = {}
        for group in valid_groups:
            key = group.get("label_id") or (
                group.get("label_number"),
                group.get("matches", [(0, {})])[0][1].get("subject"),
                group.get("matches", [(0, {})])[0][1].get("number"),
            )
            score = group.get("matches", [(0, {})])[0][0]
            if key not in unique_groups or score > unique_groups[key].get("matches", [(0, {})])[0][0]:
                unique_groups[key] = group
        valid_groups = list(unique_groups.values())
        filename = Path(path).name
        if not self.has_displayed_match:
            self.answers.delete("1.0", "end")
            self.has_displayed_match = True
        self.ocr.insert("end", f"\n--- {filename} ---\n{txt}\n")
        self.ocr.see("end")
        self.answers.insert("end", f"\n[{filename}]\n", "file")
        self.results.insert("end", f"\n\nẢNH ĐÃ ĐỐI CHIẾU: {filename}\n")
        for group in valid_groups:
            top_score, top_item = group["matches"][0]
            test_id = group.get("label_id")
            if test_id:
                self.answers.insert("end", f"[{test_id}] ", "file")
            self.answers.insert("end", f"{SUBJECT_NAMES[top_item['subject']]} • Câu {top_item['number']}: ", "answer")
            self.answers.insert("end", f"{self.answer_text_for_item(top_item, group.get('query', ''), group.get('image_options'))}\n", "answer")
            if top_score < 62:
                self.answers.insert("end", "Độ khớp còn thấp; vui lòng kiểm tra lại ảnh/câu hỏi.\n", "note")
            if group.get("label_id"):
                self.results.insert("end", f"Mã câu kiểm thử nhận diện: {group['label_id']}\n")
            self.add_item_result(top_item, top_score, group["query"], group.get("label_number"))
            if top_score < 62:
                self.results.insert("end", "Gợi ý: đối chiếu lại nguyên văn câu hỏi và phương án; kết quả chưa đủ chắc chắn.\n")
            if len(group["matches"]) > 1 and group["matches"][1][0] >= top_score - 7:
                self.results.insert("end", "Các câu gần tương đương khác:\n")
                for sc, it in group["matches"][1:3]:
                    self.results.insert("end", f"• Câu {it['number']} – {SUBJECT_NAMES[it['subject']]} ({sc:.1f}/100)\n")
        self.answers.see("end")
        self.ocr.see("end")
        self.results.see("end")

    def show_error(self, path, err):
        # Kept for compatibility with any prior caller; do not list failed files in results.
        self.status.set(f"Lỗi OCR khi xử lý ảnh: {err}")

    def lookup_manual(self):
        try:
            n = int(self.manual_num.get().strip())
        except ValueError:
            messagebox.showwarning("Thiếu số câu", "Nhập số câu, ví dụ 34.")
            return
        key = self.key_for_subject()
        if key is None:
            messagebox.showinfo("Chọn môn học", "Chọn môn học trước khi tra cứu theo số câu.")
            return
        item = BANK.get(key, {}).get(str(n))
        if not item:
            messagebox.showwarning("Không có câu", "Số câu nằm ngoài phạm vi ngân hàng.")
            return
        if not self.has_displayed_match:
            self.answers.delete("1.0", "end")
            self.has_displayed_match = True
        self.answers.insert("end", f"\n[TRA CỨU THỦ CÔNG]\n", "file")
        self.answers.insert("end", f"{SUBJECT_NAMES[item['subject']]} • Câu {item['number']}: ", "answer")
        self.answers.insert("end", f"{self.answer_text_for_item(item, '')}\n", "answer")
        self.add_item_result(item, 100, "", n)
        self.answers.see("end")
        self.status.set(f"Đã tra {SUBJECT_NAMES[key]} – câu {n}")

    def clear(self):
        self.answers.delete("1.0", "end")
        self.answers.insert("end", "Sau khi đối chiếu, đáp án tìm được trên từng ảnh sẽ hiển thị tại đây.\n", "empty")
        self.has_displayed_match = False
        self.ocr.delete("1.0", "end")
        self.results.delete("1.0", "end")
        self.status.set("Đã xóa kết quả hiển thị")


if __name__ == "__main__":
    root = tk.Tk()
    App(root)
    root.mainloop()
