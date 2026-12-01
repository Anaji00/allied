"""OCR engine pilot on SYNTHETIC bilingual quotations (made here; never a real customer file, never the real database).

It draws five English + Simplified Chinese vendor quotations with known price lines and words, runs every engine that is installed, and writes a per-page, per-engine report of which price lines and words
were read correctly. Engines that are not installed are listed as "not installed", not guessed at. Nothing here is imported by the app, nothing is sent anywhere, and no network call is made by this script
(an engine may download its own model on first use: run the pilot with the network off once the models are in place).

    python scripts/ocr_pilot.py [output folder]          default: a new folder under the system temp folder

Engines tried when present: Tesseract (pytesseract, eng+chi_sim), PaddleOCR (Apache-2.0), Docling (MIT), OCRmyPDF (MPL-2.0). Surya is not tried: GPL-3.0 code plus a restrictive model licence, check first.
No OCR reads handwriting reliably, so in the app every amount, PO number and date stays "needs a person to confirm"; this report only says which engine gets the printed lines right."""
import importlib
import io
import json
import re
import sys
import tempfile
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from PIL import Image, ImageDraw, ImageFont

FONTS = ["C:/Windows/Fonts/msyh.ttc", "C:/Windows/Fonts/simsun.ttc", "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc", "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"]

# (English description, Chinese description, qty, unit price)
LINES = [
    [("Liner plate AR400 10mm", "耐磨衬板", 20, "48.50"), ("Wear bar 50x25", "耐磨条", 5, "112.00"), ("Mounting bolt set", "安装螺栓", 40, "3.75")],
    [("Hammer tip carbide", "硬质合金锤头", 12, "86.20"), ("Screen plate 6mm", "筛板", 4, "540.00")],
    [("Chute liner left", "溜槽衬板左", 8, "230.00"), ("Chute liner right", "溜槽衬板右", 8, "230.00"), ("Backing plate", "背板", 16, "19.90")],
    [("Ceramic tile 150x100", "陶瓷衬砖", 300, "6.40"), ("Epoxy adhesive 5kg", "环氧胶", 10, "42.00")],
    [("Flight screw segment", "螺旋叶片", 6, "960.00"), ("Hanger bearing", "吊轴承", 6, "275.50"), ("Shaft coupling", "联轴器", 2, "1180.00")],
]


def _font(size: int) -> Any:
    for f in FONTS:
        if Path(f).exists():
            try:
                return ImageFont.truetype(f, size)
            except OSError:
                continue
    return ImageFont.load_default()


def _money(qty: int, unit: str) -> str:
    return f"{qty * float(unit):,.2f}"


def make_pages(out_dir: Path) -> List[Dict[str, Any]]:
    """Five pages. Each: {page, path, price_lines: [amounts that must be read], words: [English and Chinese words that must be read]}."""
    pages = []
    big, small = _font(30), _font(24)
    for n, lines in enumerate(LINES, start=1):
        img = Image.new("RGB", (1500, 900), "white")
        d = ImageDraw.Draw(img)
        d.text((60, 40), f"QUOTATION 报价单  No. Q-{n:04d}", fill="black", font=big)
        d.text((60, 100), "Item / 品名            Qty / 数量     Unit / 单价     Total / 合计", fill="black", font=small)
        y, amounts, words = 170, [], ["QUOTATION", "报价单"]
        for en, zh, qty, unit in lines:
            total = _money(qty, unit)
            d.text((60, y), f"{en} {zh}", fill="black", font=small)
            d.text((760, y), f"{qty}", fill="black", font=small)
            d.text((960, y), f"${float(unit):,.2f}", fill="black", font=small)
            d.text((1200, y), f"${total}", fill="black", font=small)
            amounts += [f"{float(unit):,.2f}", total]
            words += [en.split()[0], zh]
            y += 60
        d.text((60, y + 40), "Lead time 交货期: 6 weeks / 6周", fill="black", font=small)
        words += ["Lead", "交货期"]
        path = out_dir / f"quote_{n}.png"
        img.save(path)
        pages.append({"page": n, "path": str(path), "price_lines": amounts, "words": words})
    return pages


def _norm(text: str) -> str:
    s = re.sub(r"\s+", " ", (text or "").replace("，", ",").replace("：", ":"))
    return re.sub(r"(?<=[一-鿿]) (?=[一-鿿])", "", s)           # Tesseract puts a space between Chinese characters: the words are still right


def score(text: str, page: Dict[str, Any]) -> Dict[str, Any]:
    """Which of the page's amounts and words appear in what the engine read. An amount counts only as a whole number (45.5 is not found inside 145.50)."""
    t = _norm(text)
    got_amounts = [a for a in page["price_lines"] if re.search(r"(?<![\d.,])" + re.escape(a) + r"(?![\d])", t)]
    got_words = [w for w in page["words"] if w.lower() in t.lower()]
    return {"amounts_read": len(got_amounts), "amounts_total": len(page["price_lines"]), "missed_amounts": [a for a in page["price_lines"] if a not in got_amounts],
            "words_read": len(got_words), "words_total": len(page["words"]), "missed_words": [w for w in page["words"] if w not in got_words]}


def _has(mod: str) -> bool:
    try:
        importlib.import_module(mod)
        return True
    except Exception:  # noqa: BLE001
        return False


def engines() -> Dict[str, Optional[Callable[[str], str]]]:
    """name -> function(image path) -> text, or None when that engine is not installed."""
    out: Dict[str, Optional[Callable[[str], str]]] = {}
    if _has("pytesseract"):
        import pytesseract

        import os
        import shutil

        exe = shutil.which("tesseract") or next((c for c in (r"C:\Program Files\Tesseract-OCR\tesseract.exe", r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe", "/usr/bin/tesseract", "/usr/local/bin/tesseract") if os.path.isfile(c)), None)
        if not exe:
            out["tesseract"] = None
        else:
            pytesseract.pytesseract.tesseract_cmd = exe
            local = Path(__file__).resolve().parents[1] / "tessdata"
            if not os.environ.get("TESSDATA_PREFIX") and (local / "chi_sim.traineddata").is_file():
                os.environ["TESSDATA_PREFIX"] = str(local)

            def tess(path: str) -> str:
                return pytesseract.image_to_string(Image.open(path), lang="eng+chi_sim")
            out["tesseract"] = tess
    else:
        out["tesseract"] = None
    if _has("paddleocr"):
        def paddle(path: str) -> str:
            from paddleocr import PaddleOCR

            res = PaddleOCR(lang="ch", use_doc_orientation_classify=False, use_doc_unwarping=False, use_textline_orientation=False).predict(path)
            lines: List[str] = []
            for r in res or []:                                   # PaddleOCR 3.x: one result per image, the lines are under "rec_texts"
                lines += [str(x) for x in (r["rec_texts"] or [])]
            return "\n".join(lines)
        out["paddleocr"] = paddle
    else:
        out["paddleocr"] = None
    if _has("docling"):
        def docling(path: str) -> str:
            from docling.document_converter import DocumentConverter

            return DocumentConverter().convert(path).document.export_to_markdown()
        out["docling"] = docling
    else:
        out["docling"] = None
    if _has("ocrmypdf"):
        def ocrmypdf(path: str) -> str:
            import fitz
            import ocrmypdf as om

            tmp = Path(tempfile.mkdtemp(prefix="ocrpilot_"))
            src, dst = tmp / "in.pdf", tmp / "out.pdf"
            Image.open(path).convert("RGB").save(src, "PDF")
            om.ocr(str(src), str(dst), language=["eng", "chi_sim"], force_ocr=True, progress_bar=False)
            return "\n".join(p.get_text() for p in fitz.open(dst))
        out["ocrmypdf"] = ocrmypdf
    else:
        out["ocrmypdf"] = None
    return out


def run(out_dir: Path, engine_map: Optional[Dict[str, Optional[Callable[[str], str]]]] = None) -> Dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    pages = make_pages(out_dir)
    engine_map = engines() if engine_map is None else engine_map
    report: Dict[str, Any] = {"pages": len(pages), "engines": {}, "note": "Printed synthetic pages only. Every amount, PO number and date read from a real scan still needs a person to confirm."}
    for name, fn in engine_map.items():
        if fn is None:
            report["engines"][name] = {"installed": False}
            continue
        rows = []
        for pg in pages:
            try:
                rows.append({"page": pg["page"], **score(fn(pg["path"]), pg)})
            except Exception as exc:  # noqa: BLE001 - one engine failing never stops the others
                rows.append({"page": pg["page"], "error": f"{type(exc).__name__}: {str(exc)[:120]}"})
        report["engines"][name] = {"installed": True, "pages": rows,
                                   "amounts_read": sum(r.get("amounts_read", 0) for r in rows), "amounts_total": sum(r.get("amounts_total", 0) for r in rows),
                                   "words_read": sum(r.get("words_read", 0) for r in rows), "words_total": sum(r.get("words_total", 0) for r in rows)}
    (out_dir / "report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    lines = ["# OCR pilot (synthetic bilingual quotations)", "", "| Engine | Price lines read | Words read |", "|---|---|---|"]
    for name, r in report["engines"].items():
        lines.append(f"| {name} | not installed | not installed |" if not r["installed"] else f"| {name} | {r['amounts_read']} of {r['amounts_total']} | {r['words_read']} of {r['words_total']} |")
    lines += ["", report["note"]]
    (out_dir / "report.md").write_text("\n".join(lines), encoding="utf-8")
    return report


if __name__ == "__main__":
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(tempfile.mkdtemp(prefix="allied_ocr_pilot_"))
    rep = run(target)
    print(json.dumps({k: (v if k != "engines" else {n: ({kk: vv for kk, vv in e.items() if kk != "pages"}) for n, e in v.items()}) for k, v in rep.items()}, indent=2, ensure_ascii=False))
    print("Report written to", target)
