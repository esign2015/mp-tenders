from portal_fee_exceptions import verified_fee_omission
from district_mapping import resolve_district
import csv
import json
import os
import re
from datetime import datetime, timezone, timedelta
from pathlib import Path
from decimal import Decimal, InvalidOperation
from xml.sax.saxutils import escape
from urllib import request, parse

from reportlab.lib import colors
from reportlab.lib.pagesizes import A3, landscape
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.platypus import LongTable, TableStyle, Paragraph, Spacer, BaseDocTemplate, PageTemplate, Frame
from reportlab.pdfgen.canvas import Canvas
from pdf_promotions import draw_table_promotions, TABLE_PROMOTION_HEIGHT, TABLE_PROMOTION_BOTTOM

IST = timezone(timedelta(hours=5, minutes=30))
SITE_URL = "https://tenders.codinglms.xyz/"
TELEGRAM_URL = "https://t.me/mptendersalert"
ROOT = Path(__file__).resolve().parents[1]
CSV_PATH = Path(os.getenv("TENDER_CSV_PATH", "all_tenders_org_detailed.csv"))


def clean(value):
    return str(value or "").strip()


def data_collection_time(root):
    """Show the source capture time in IST, never a template or report time."""
    root = Path(root)
    candidates = []
    try:
        with (root / 'organisations.csv').open(encoding='utf-8-sig', newline='') as stream:
            candidates.extend(row.get('Retrieved At', '') for row in csv.DictReader(stream))
    except OSError:
        pass
    candidates.append(read_json_report(root / 'data/inventory_counts.json').get('snapshot_at', ''))
    for value in candidates:
        text = clean(value)
        if not text or not re.search(r'\d:\d{2}', text):
            continue
        try:
            stamp = datetime.fromisoformat(text.replace('Z', '+00:00'))
        except ValueError:
            stamp = None
            for fmt in ('%d/%m/%Y %H:%M:%S', '%d/%m/%Y %I:%M:%S %p',
                        '%d-%b-%Y %I:%M %p'):
                try:
                    stamp = datetime.strptime(text, fmt)
                    break
                except ValueError:
                    pass
            if stamp is None:
                continue
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=IST)
        return stamp.astimezone(IST).strftime('%d/%m/%Y %H:%M:%S IST')
    return 'उपलब्ध नहीं'


def strip_brackets(value):
    return re.sub(r"^\[|\]$", "", clean(value))


def parse_date(value):
    text = clean(value)
    text = re.sub(r"[\[\]]", "", text)
    text = re.sub(r"\s+", " ", text).strip()

    # Prefer a complete date + time so PDF ordering uses the actual closing time.
    datetime_patterns = (
        r"\b\d{1,2}/\d{1,2}/\d{4}\s+\d{1,2}:\d{2}\s*(?:AM|PM)?\b",
        r"\b\d{1,2}-\d{1,2}-\d{4}\s+\d{1,2}:\d{2}\s*(?:AM|PM)?\b",
        r"\b\d{4}-\d{1,2}-\d{1,2}\s+\d{1,2}:\d{2}(?::\d{2})?\b",
    )
    candidates = []
    for pattern in datetime_patterns:
        m = re.search(pattern, text, flags=re.I)
        if m:
            candidates.append(m.group(0))

    for candidate in candidates + [text]:
        candidate = candidate.strip()
        for fmt in (
            "%d/%m/%Y %I:%M %p", "%d/%m/%Y %H:%M",
            "%d-%m-%Y %I:%M %p", "%d-%m-%Y %H:%M",
            "%d-%b-%Y %I:%M %p", "%d-%b-%Y %H:%M",
            "%d-%B-%Y %I:%M %p", "%d-%B-%Y %H:%M",
            "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M",
            "%d/%m/%Y", "%d-%m-%Y", "%d-%b-%Y", "%d-%B-%Y", "%Y-%m-%d",
        ):
            try:
                return datetime.strptime(candidate, fmt).replace(tzinfo=IST)
            except ValueError:
                pass

    m = re.search(r"(\d{1,2})[/-](\d{1,2})[/-](\d{4})", text)
    if m:
        try:
            return datetime(int(m.group(3)), int(m.group(2)), int(m.group(1)), tzinfo=IST)
        except ValueError:
            pass
    return None


def valid_reference(value):
    text = strip_brackets(value)
    return "" if re.search(r"\b20\d{2}_[A-Z0-9]+_\d+_\d+\b", text, re.I) else text


def load_report_rows(path=CSV_PATH, now=None, *, include_inactive=False):
    """Join the same detail and current-list fields used by the dashboard."""
    path = Path(path)
    by_id = {}
    for source in (path,):
        if not source.exists():
            continue
        with source.open(encoding="utf-8-sig", newline="") as stream:
            for row in csv.DictReader(stream):
                tid = clean(row.get("Tender ID"))
                if not tid:
                    continue
                row["Reference Number"] = valid_reference(row.get("Reference Number"))
                base = by_id.setdefault(tid, dict(row))
                for key, value in row.items():
                    if not clean(base.get(key)) and clean(value):
                        base[key] = value
    listing = path.parent / "organisation_tenders.csv"
    if listing.exists():
        with listing.open(encoding="utf-8-sig", newline="") as stream:
            for row in csv.DictReader(stream):
                tid = clean(row.get("Tender ID"))
                if not tid:
                    continue
                base = by_id.setdefault(tid, {})
                for key in ("Tender ID", "Title", "Published Date", "Closing Date", "Opening Date"):
                    if clean(row.get(key)) and (not clean(base.get(key)) or not clean(base.get("Collector Updated At"))):
                        base[key] = row[key]
                reference = valid_reference(row.get("Reference Number"))
                if reference:
                    base["Reference Number"] = reference
                base["Reference Number"] = valid_reference(base.get("Reference Number"))
    details = path.parent / "tender_details.csv"
    if details.exists():
        with details.open(encoding="utf-8-sig", newline="") as stream:
            for row in csv.DictReader(stream):
                base = by_id.get(clean(row.get("Tender ID")))
                if base is None:
                    continue  # Do not add historical detail-only records.
                row["Reference Number"] = valid_reference(row.get("Reference Number"))
                for key, value in row.items():
                    if not clean(base.get(key)) and clean(value):
                        base[key] = value
    return list(by_id.values())

def morning_inventory_rows(rows, root):
    """Use the latest official organisation list, also on extraction failure.

    Old master-only tenders must not reappear when yesterday's evening guard
    expires at midnight. Missing details do not exclude a copied Tender ID.
    """
    path = Path(root) / "organisation_tenders.csv"
    try:
        with path.open(encoding="utf-8-sig", newline="") as stream:
            ids = {clean(row.get("Tender ID")) for row in csv.DictReader(stream)} - {""}
    except OSError:
        ids = set()
    return [row for row in rows if clean(row.get("Tender ID")) in ids] if ids else rows


def current_portal_ids(root, now=None):
    """The latest copied list defines membership, also when extraction fails.

    Details only enrich IDs; old master-only rows never add live tenders.
    A verified snapshot is a fallback when the copied CSV is unavailable.
    """
    listing = Path(root) / "organisation_tenders.csv"
    try:
        with listing.open(encoding="utf-8-sig", newline="") as stream:
            reader = csv.DictReader(stream)
            if "Tender ID" in (reader.fieldnames or []):
                return {clean(row.get("Tender ID")) for row in reader} - {""}
    except OSError:
        pass
    now = (now or datetime.now(IST)).astimezone(IST)
    try:
        snapshot = json.loads((Path(root) / "data/live_snapshot.json").read_text())
        stamp = datetime.fromisoformat(snapshot.get("snapshot_at", ""))
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=IST)
        stamp = stamp.astimezone(IST)
    except (OSError, ValueError, TypeError):
        return None
    if snapshot.get("verified") is not True or stamp > now:
        return None
    return set(snapshot.get("tender_ids") or [])


def live_rows(rows, now=None, root=None):
    now = now or datetime.now(IST)
    return [row for row in rows if not re.search(r"cancel|retender|withdraw", clean(row.get("Status")), re.I)
            and (closing := parse_date(row.get("Closing Date"))) and closing > now]


def fee_amount(value):
    text = clean(value).replace(",", "").replace("₹", "").strip()
    if not re.fullmatch(r"\d+(?:\.\d+)?", text):
        return None
    try:
        return Decimal(text)
    except InvalidOperation:
        return None


def total_tender_fee(row):
    values = [fee_amount(row.get(key)) for key in ("EMD Fee", "Tender Fee", "Processing Fee")]
    return sum(values, Decimal(0)) if all(value is not None for value in values) else None


def fee_text(value):
    if value is None:
        return "Checking"
    return format(value, ",.2f")


def is_on_date(value, target):
    dt = parse_date(value)
    return bool(dt and dt.date() == target)


def closing_sort_key(row):
    """
    Sort PDFs by exact Closing Date + Closing Time, earliest first.
    Rows without a usable closing date/time go to the end.
    """
    dt = parse_date(row.get("Closing Date"))
    if dt is None:
        return (1, datetime.max.replace(tzinfo=IST))
    return (0, dt)


def report_location(row):
    """Use saved geography, falling back to the dashboard's district mapping."""
    missing = {"", "-", "na", "n/a", "none", "null", "checking"}
    district = strip_brackets(row.get("District"))
    if district.casefold() in missing:
        district = resolve_district(row)
    pin = strip_brackets(row.get("Pincode"))
    if not re.fullmatch(r"[1-9]\d{5}", pin):
        pin = ""
    return district, pin


def district_pincode_sort_key(row):
    """District A-Z, PIN ascending, then exact closing time and Tender ID."""
    district, pin = report_location(row)
    return (not bool(district), district.casefold(), not bool(pin), pin,
            closing_sort_key(row), clean(row.get("Tender ID")))


def telegram_message(token, chat_id, text):
    data = parse.urlencode({
        "chat_id": chat_id,
        "text": text,
        "disable_web_page_preview": "false",
    }).encode()
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    with request.urlopen(request.Request(url, data=data), timeout=30) as r:
        body = r.read().decode()
        result = json.loads(body)
        if not result.get("ok"):
            raise RuntimeError(result.get("description", "Telegram message failed"))
        return result


def telegram_document(token, chat_id, path, caption):
    boundary = "----MPTendersBoundaryA7C1"
    head = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="chat_id"\r\n\r\n{chat_id}\r\n'
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="caption"\r\n\r\n{caption}\r\n'
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="document"; filename="{path.name}"\r\n'
        "Content-Type: application/pdf\r\n\r\n"
    ).encode()
    body = head + path.read_bytes() + f"\r\n--{boundary}--\r\n".encode()
    url = f"https://api.telegram.org/bot{token}/sendDocument"
    req = request.Request(
        url, data=body,
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
        method="POST",
    )
    with request.urlopen(req, timeout=120) as r:
        result = r.read().decode()
        payload = json.loads(result)
        if not payload.get("ok"):
            raise RuntimeError(payload.get("description", "Telegram document failed"))
        return payload


def make_pdf(rows, filename, report_title, total_available=None, filter_detail="All Tenders", filter_live=True):
    rows = live_rows(rows) if filter_live else list(rows)
    path = Path(filename)
    if total_available is None:
        total_available = len(rows)
    report_scope = f"Total Records: {len(rows)} out of {total_available} • Filter: {filter_detail} • Sort: District / PIN Code / Closing Time"
    styles = getSampleStyleSheet()
    cell = ParagraphStyle(
        "cell", parent=styles["Normal"], fontName="Helvetica",
        fontSize=8.2, leading=10.0, alignment=TA_CENTER, textColor=colors.HexColor("#233044")
    )
    center = ParagraphStyle("center", parent=cell, alignment=TA_CENTER)
    subtitle = ParagraphStyle(
        "subtitle", parent=styles["Normal"], fontName="Helvetica",
        fontSize=7.5, leading=9, alignment=TA_CENTER,
        textColor=colors.HexColor("#4b5563")
    )

    doc = BaseDocTemplate(
        str(path), pagesize=landscape(A3),
        leftMargin=18, rightMargin=18, topMargin=78, bottomMargin=24,
        title=report_title, author="SAR Digital Services, Kannod",
    )

    story = [
        Paragraph("SAR Digital Services, Kannod", ParagraphStyle(
            "t", parent=styles["Title"], fontName="Helvetica-Bold",
            fontSize=15, textColor=colors.HexColor("#14376e"),
            alignment=TA_CENTER, leading=18, spaceAfter=2
        )),
        Paragraph("MP Tender Live Dashboard", subtitle),
        Spacer(1, 4),
        Paragraph(report_title, subtitle),
        Paragraph(report_scope, ParagraphStyle(
            "scope", parent=subtitle, fontName="Helvetica-Bold",
            fontSize=7.5, textColor=colors.HexColor("#14376e")
        )),
        Spacer(1, 7),
    ]

    header_style = ParagraphStyle("table_header", parent=center, fontName="Helvetica-Bold",
                                  fontSize=7.5, leading=9, textColor=colors.white)
    header = [Paragraph(label, header_style) for label in (
        "No.", "Tender ID", "District", "PIN Code", "Closing Date", "Title", "Ref.No.", "PAC Amount",
        "EMD Fee", "Form Fee", "Processing Fee", "Total Fee<br/>(EMD + Form + Processing)"
    )]
    # Group every report by District and PIN, with closing time within each PIN.
    # LongTable automatically fills each page with as many complete rows as
    # fit. There is deliberately NO fixed 15-row page limit.
    rows = sorted(rows, key=district_pincode_sort_key)

    data = [header]
    for offset, row in enumerate(rows, 1):
        district, pin = report_location(row)
        data.append([
            Paragraph(str(offset), center),
            Paragraph(escape(strip_brackets(row.get("Tender ID"))), cell),
            Paragraph(escape(district) or "-", cell),
            Paragraph(pin or "-", center),
            Paragraph(clean(row.get("Closing Date")), center),
            Paragraph(escape(strip_brackets(row.get("Title"))), cell),
            Paragraph(escape(valid_reference(row.get("Reference Number"))) or "-", cell),
            Paragraph(fee_text(fee_amount(row.get("PAC Amount"))) if clean(row.get("PAC Amount")).upper() not in {"NA", "N/A"} else "NA", center),
            Paragraph(fee_text(fee_amount(row.get("EMD Fee"))), center),
            Paragraph(fee_text(fee_amount(row.get("Tender Fee"))), center),
            Paragraph("Not provided" if verified_fee_omission(row) else fee_text(fee_amount(row.get("Processing Fee"))), center),
            Paragraph("Not available" if verified_fee_omission(row) else fee_text(total_tender_fee(row)), center),
        ])

    table = LongTable(
        data,
        colWidths=[28, 112, 80, 60, 98, 224, 140, 80, 70, 70, 78, 100],
        repeatRows=1,
        splitByRow=1,
        splitInRow=0,
    )
    table.setStyle(TableStyle([
        ("BACKGROUND", (0,0), (-1,0), colors.HexColor("#14376e")),
        ("TEXTCOLOR", (0,0), (-1,0), colors.white),
        ("FONTNAME", (0,0), (-1,0), "Helvetica-Bold"),
        ("FONTSIZE", (0,0), (-1,0), 9),
        ("ALIGN", (0,0), (-1,-1), "CENTER"),
        ("VALIGN", (0,0), (-1,-1), "MIDDLE"),
        ("GRID", (0,0), (-1,-1), 0.35, colors.HexColor("#cdd7e4")),
        ("ROWBACKGROUNDS", (0,1), (-1,-1), [colors.white, colors.HexColor("#ebf3fc")]),
        ("LEFTPADDING", (0,0), (-1,-1), 5),
        ("RIGHTPADDING", (0,0), (-1,-1), 5),
        ("TOPPADDING", (0,0), (-1,-1), 5),
        ("BOTTOMPADDING", (0,0), (-1,-1), 5),
    ]))
    story.append(table)
    if not rows:
        story.extend([Spacer(1, 18), Paragraph("No tenders match this report. Total Records: 0.", subtitle)])

    generated = datetime.now(IST).strftime("%d/%m/%Y %I:%M %p IST")

    def page_header_footer(canvas, document):
        w, h = landscape(A3)
        canvas.saveState()

        # Dedicated header band: keep ALL header text inside the band and
        # leave enough top margin so the table can never overlap it.
        header_h = 56
        canvas.setFillColor(colors.HexColor("#14376e"))
        canvas.rect(0, h-header_h, w, header_h, fill=1, stroke=0)

        # Telegram button - left
        canvas.setFillColor(colors.HexColor("#0088cc"))
        canvas.roundRect(18, h-22, 58, 12, 3, fill=1, stroke=0)
        canvas.setFillColor(colors.white)
        canvas.setFont("Helvetica-Bold", 7.5)
        canvas.drawCentredString(47, h-18, "Get Daily Alert")
        canvas.linkURL(TELEGRAM_URL, (18, h-22, 76, h-10), relative=0)

        # Website button - right
        canvas.setFillColor(colors.HexColor("#2563eb"))
        canvas.roundRect(w-76, h-22, 58, 12, 3, fill=1, stroke=0)
        canvas.setFillColor(colors.white)
        canvas.drawCentredString(w-47, h-18, "Website")
        canvas.linkURL(SITE_URL, (w-76, h-22, w-18, h-10), relative=0)

        canvas.setFont("Helvetica-Bold", 12)
        canvas.drawCentredString(w/2, h-13, "SAR Digital Services, Kannod")
        canvas.setFont("Helvetica", 7)
        canvas.drawCentredString(w/2, h-26, "MP Tender Live Dashboard")
        canvas.setFont("Helvetica-Bold", 6.5)
        canvas.drawCentredString(w/2, h-38, "For DSC & E-Tendering Services • Contact Admin: t.me/rdgyan")
        canvas.setFont("Helvetica-Bold", 7)
        canvas.drawCentredString(w/2, h-50, report_scope)
        canvas.linkURL("https://t.me/rdgyan", (w/2-85, h-53, w/2+85, h-41), relative=0)

        # Footer
        canvas.setFillColor(colors.HexColor("#14376e"))
        canvas.rect(0, 0, w, 16, fill=1, stroke=0)
        canvas.setFillColor(colors.white)
        canvas.setFont("Helvetica", 6.5)
        canvas.drawString(18, 6, "SAR Digital Services, Kannod • Contact Admin: t.me/rdgyan")
        canvas.linkURL("https://t.me/rdgyan", (18, 4, 125, 11), relative=0)
        canvas.drawRightString(w-18, 6, f"Page {document.page} • Generated {generated}")
        canvas.restoreState()

    # Reserve a small strip so even a full final page can carry both adverts.
    # The final page count is known only after the table has finished flowing.
    class PromotionCanvas(Canvas):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self._report_pages = []

        def showPage(self):
            self._report_pages.append(dict(self.__dict__))
            self._startPage()

        def save(self):
            page_count = len(self._report_pages)
            annotation_count = self._annotationCount
            for state in self._report_pages:
                self.__dict__.update(state)
                # Header links were registered during layout. Footer links
                # must use new IDs across all replayed pages.
                self._annotationCount = annotation_count
                if self._pageNumber % 2 == 1 or self._pageNumber == page_count:
                    draw_table_promotions(self, w, h)
                annotation_count = self._annotationCount
                Canvas.showPage(self)
            Canvas.save(self)

    w, h = landscape(A3)
    bottom = TABLE_PROMOTION_BOTTOM + TABLE_PROMOTION_HEIGHT + 10
    doc.addPageTemplates([
        PageTemplate(id='table', frames=[Frame(18, bottom, w-36, h-78-bottom, id='table-frame')],
                     onPage=page_header_footer),
    ])
    doc.build(story, canvasmaker=PromotionCanvas)
    return path


def main():
    token = clean(os.getenv("TELEGRAM_BOT_TOKEN"))
    chat_id = clean(os.getenv("TELEGRAM_CHAT_ID"))
    mode = clean(os.getenv("NOTIFY_MODE", "evening_new")).lower()
    if mode in {'evening_total', 'evening'}:
        print('All-Tender Telegram reports are disabled.')
        return 0
    if not token or not chat_id:
        raise RuntimeError("TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID secrets are missing.")
    if not CSV_PATH.exists() and not (CSV_PATH.parent / "organisation_tenders.csv").exists():
        raise FileNotFoundError("No available tender list or detail CSV")

    now = datetime.now(IST)
    today = now.date()
    include_inactive = mode == "morning_bundle" or (mode == "manual" and os.getenv("MANUAL_REPORT") == "new_last_3_days")
    published_rows = load_report_rows(include_inactive=include_inactive)
    rows = live_rows(published_rows, now)
    footer = f"🌐 वेबसाइट: {SITE_URL}\n\n📢 टेलीग्राम चैनल: {TELEGRAM_URL}\n\n👤 व्यवस्थापक: https://t.me/rdgyan"
    if mode == "manual":
        report = clean(os.getenv("MANUAL_REPORT", "closing_today")).lower()
        view = clean(os.getenv("MANUAL_VIEW", "table")).lower()
        if report not in {"closing_today", "closing_tomorrow", "new_today", "new_last_3_days"} or view != "table":
            raise RuntimeError("Invalid manual report or view")
    else:
        report = {"morning":"closing_today", "afternoon":"closing_tomorrow", "evening_new":"new_today", "morning_bundle":"closing_today"}.get(mode)
        view = "table"
        if report is None:
            raise RuntimeError(f"Unknown NOTIFY_MODE: {mode}")

    reports = (report, "new_last_3_days") if mode == "morning_bundle" else (report,)
    for report in reports:
        send_report(token, chat_id, mode, report, rows, published_rows, now, footer)
    return 0


def report_freshness_note(root, rows, now, scraper_result):
    # Freshness is based on actual tender observations, not import attempts.
    cutoff = now.astimezone(IST).replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(hours=5)
    def stamp(value):
        try:
            dt = datetime.fromisoformat(clean(value).replace("Z", "+00:00"))
            return dt.replace(tzinfo=IST) if dt.tzinfo is None else dt.astimezone(IST)
        except (ValueError, TypeError):
            return None
    def recent(value):
        dt = stamp(value)
        return dt is not None and cutoff <= dt <= now
    audit = read_json_report(Path(root) / "data/collector_import.json")
    snapshot = read_json_report(Path(root) / "data/live_snapshot.json")
    verified = audit.get("verified_active_run") or {}
    latest = audit.get("latest_active_run") or {}
    collector_verified = (verified.get("state") == "verified" and recent(verified.get("recorded_at"))
                          and latest.get("id") == verified.get("id") and latest.get("state") == "verified")
    # A recent finalizer timestamp is not evidence of a recent portal fetch.
    try:
        with (Path(root) / 'organisations.csv').open(encoding='utf-8-sig', newline='') as stream:
            observed = [row.get('Retrieved At') or row.get('Collected At') for row in csv.DictReader(stream)]
    except OSError:
        observed = []
    snapshot_verified = (snapshot.get("verified") is True and recent(snapshot.get("snapshot_at"))
                         and bool(observed) and all(recent(value) for value in observed))
    fresh = any(recent(row.get("Collector Updated At")) or recent(row.get("Tested At")) for row in rows)
    print(f"Report freshness: scraper={scraper_result!r}, collector_verified={collector_verified}, snapshot_verified={snapshot_verified}, recent_rows={fresh}")
    if collector_verified or snapshot_verified:
        return ""
    if fresh:
        return "ℹ️ नवीनतम उपलब्ध डेटा के आधार पर सूची; सभी टेंडर का मिलान अभी पूरा नहीं हुआ है।\n"
    return "ℹ️ पिछले उपलब्ध डेटा के आधार पर सूची; नवीनतम संग्रह की पुष्टि नहीं हुई है।\n"


def send_report(token, chat_id, mode, report, rows, published_rows, now, footer):
    today = now.date()
    d = today.strftime("%d-%m-%Y")
    if report == "closing_today":
        selected = [r for r in rows if is_on_date(r.get("Closing Date"), today)]
        label, english = "आज अंतिम तिथि वाले टेंडर", "Closing Today"
        heading = f"📋 आज ({today.strftime('%d-%m-%Y')}) अंतिम तिथि वाले {len(selected)} टेंडर की सूची"
    elif report == "closing_tomorrow":
        tomorrow = today + timedelta(days=1)
        selected = [r for r in rows if is_on_date(r.get("Closing Date"), tomorrow)]
        label, english = f"कल अंतिम तिथि वाले टेंडर ({tomorrow.strftime('%d/%m/%Y')})", "Closing Tomorrow"
        heading = f"📋 कल ({tomorrow.strftime('%d-%m-%Y')}) अंतिम तिथि वाले {len(selected)} टेंडर की सूची"
    elif report == "new_last_3_days":
        start = today - timedelta(days=2)
        selected = [r for r in published_rows
                    if (stamp := parse_date(r.get("Published Date"))) and start <= stamp.date() <= today and stamp <= now]
        english = "New Published Last 3 Days"
        heading = (f"📋 पिछले 3 दिनों में प्रकाशित {len(selected)} टेंडर की सूची "
                   f"({start:%d-%m-%Y} से {today:%d-%m-%Y})")
    else:
        selected = [r for r in rows if is_on_date(r.get("Published Date"), today)]
        label, english = "आज प्रकाशित नए टेंडर", "New Published Today"
        heading = f"📋 आज ({today.strftime('%d-%m-%Y')}) प्रकाशित हुए {len(selected)} टेंडर की सूची"
    selected = sorted(selected, key=district_pincode_sort_key)
    result = os.getenv("MORNING_EXTRACTION_RESULT", "")
    fallback_note = report_freshness_note(CSV_PATH.parent, published_rows, now, result)
    summary = {}
    try:
        with (CSV_PATH.parent / 'organisations.csv').open(encoding='utf-8-sig', newline='') as stream:
            summary['portal_tender_count'] = sum(int(re.sub(r'\D','',clean(r.get('Tender Count'))) or 0) for r in csv.DictReader(stream))
    except OSError:
        pass
    source_time = data_collection_time(CSV_PATH.parent)
    portal_count = summary.get('portal_tender_count', 'उपलब्ध नहीं')
    message = (
        f"🔔 एमपी टेंडर्स अलर्ट {heading}\n\n"
        + fallback_note
        + ("ℹ️ इस सूची में शून्य टेंडर हैं; शून्य रिकॉर्ड वाली PDF संलग्न है।\n" if not selected else "")
        + footer
    )
    title = f"{english} {d} • {len(selected)} tenders"
    report_date = today + timedelta(days=1) if report == "closing_tomorrow" else today
    filename = f"MP_Tenders_{english.replace(' ', '_')}_{report_date.strftime('%d-%m-%Y')}.pdf"
    pdf = make_pdf(selected, filename, title, total_available=len(published_rows if report == "new_last_3_days" else rows), filter_detail=english, filter_live=False)
    # Generated manifest; scheduled delivery logs a separate confirmed receipt.
    print('Report manifest: ' + json.dumps({'report': report, 'as_of': now.isoformat(),
        'source_collection_time': source_time, 'count': len(selected),
        'tender_ids': [clean(r.get('Tender ID')) for r in selected]}, ensure_ascii=False), flush=True)
    telegram_document(token, chat_id, pdf, message)


def read_json_report(path):
    try:
        return json.loads(Path(path).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}


if __name__ == '__main__':
    raise SystemExit(main())
