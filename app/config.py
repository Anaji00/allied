"""Runtime configuration and environment settings for Allied Universal Bridge."""

from pathlib import Path
from typing import Optional
import re as _re

from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings with Pydantic V2 validation and .env parsing."""

    # Application
    APP_NAME: str = "Allied Universal Bridge"
    APP_ENV: str = "development"
    PORT: int = 8000
    DEBUG: bool = True
    LOG_LEVEL: str = "INFO"
    SECRET_KEY: str = "allied_universal_bridge_default_key"

    # Ollama Local LLM Agent
    OLLAMA_HOST: str = "http://127.0.0.1:11434"
    # Must be a model that is actually pulled (`ollama list`). The old default,
    # llama3.2, was not installed, so the copilot silently fell back to its
    # non-AI answers. qwen2.5 handles English, Vietnamese and Mandarin.
    OLLAMA_MODEL: str = "qwen2.5:7b"

    # AI features (app/services/ai). "groq" (default) uses Groq's free tier:
    # fast, no cost, but it is rate limited and prompts leave the building
    # (Groq keeps no inputs by default; turn on Zero Data Retention in the
    # Groq console). "ollama" runs local models; "claude" uses the Anthropic
    # API (billed, needs ANTHROPIC_API_KEY and `pip install anthropic`); "off"
    # disables AI and every feature reports that plainly instead of guessing.
    AI_PROVIDER: str = "groq"
    AI_LOCAL_ONLY: bool = False               # optional switch: True means no text, image or audio goes to Groq or any hosted AI; only local Ollama is used (default False: Groq stays on)
    AI_MASKING_ENABLED: bool = True           # customer and vendor names, emails, phones, order and part numbers, money, percentages and payment terms are replaced with placeholders before any text reaches a hosted AI, and put back locally; False only for tests
    AI_SEND_IMAGES: bool = True               # drawing images cannot be masked; True keeps today's behaviour (a person-checked redacted copy is the safe input), False refuses every image request
    REDACTION_ENFORCED: bool = True           # a drawing goes to a vendor only as a verified redacted copy (or an engineer-attested DWG); False only for tests
    GATES_ENFORCED: bool = True               # Gate 1 / Gate 2 are hard blocks (a manager can override with a reason); False only for tests
    TARIFF_STALE_DAYS: int = 30               # the tariff table is flagged stale when nothing in it was added or confirmed this long
    MARKUP_TIERS: str = "20,30,40"            # default markup percentages offered on a landed cost sheet
    ALLIED_TAX_PERCENT: str = "6.4"            # Allied's own tax, as a percent added to an item's subtotal on a quote sheet: 6.4 means x1.064, as on the owner's cost sheet (1,441.25 -> 1,533.49); changes rarely
    NON_US_TARIFF_PERCENT: str = "37.5"        # tariff on the part cost of a NON-US vendor's item; a US vendor has none (changes rarely)
    MARKUP_MULTIPLIERS: str = "1.8,2.0,2.5"    # the price options offered per item on a quote sheet: total cost x each
    SAGE_QUOTE_CSV_ENABLED: bool = False        # the staged Sage quote IMPORT file: OFF. A row that loses its Quote flag would post as a real invoice, so it is for Sage's sample company only
    SAGE_QUOTE_AR_ACCOUNT: str = "<Cash Basis>"  # the Accounts Receivable Account written on every row, exactly as Allied's Sage exports it (a literal, because the company is on cash basis)
    SAGE_QUOTE_SALES_TAX_ID: str = ""           # the Sales Tax ID on the staged quote (blank: no tax line); only an exempt id (SAGE_QUOTE_EXEMPT_TAX_IDS) may be staged, a taxed customer needs a person
    SAGE_QUOTE_EXEMPT_TAX_IDS: str = "EXEMPT"   # comma separated Sales Tax IDs that mean "no tax is charged"
    SAGE_ITEM_MAP: str = (
        '{"PIPE": ["30000", "1"], "FAB-WORK": ["30100", "2"], "FREIGHT": ["40300", "1"], '
        '"FR UPS": ["40300", "1"], "CERAMIC ELBOW": ["30000", "1"], "CERAMIC ADAPTER": ["30100", "2"], '
        '"SPOOL": ["30000", "1"], "ELBOW": ["30000", "1"], "FLEX-HOSE": ["30000", "1"], '
        '"REDUCER": ["30000", "1"], "300XL": ["30000", "2"], "SCANNING/ENGINEERING": ["30100", "2"]}'
    )   # Sage item ID -> [G/L account, tax type], from Allied's own exported lines; an item not listed cannot be staged
    SAILING_WEEKDAY: int = 3                   # a non-US vendor's sea shipment leaves only on this weekday (0 Monday ... 3 Thursday); -1 turns the rule off
    SAILING_CUTOFF_DAYS: int = 0               # days of lead the vendor needs before a sailing day
    QUOTE_VALID_DAYS: int = 30                 # how long the prices on a customer quote hold
    QUOTE_APPROVERS: str = ""                  # comma separated emails of the people who choose a price option (Athish, Doug); administrators always may; empty means administrators only
    FREIGHT_VARIANCE_PCT: float = 10.0        # freight that differs from its quote by more than this percent is flagged (only when FREIGHT_VARIANCE_ENABLED)
    FREIGHT_VARIANCE_ENABLED: bool = False    # the owner does not want freight-variance flags: off hides the flag and its note everywhere (the code is kept)
    FORCE_PASSWORD_CHANGE_ON_FIRST_SIGN_IN: bool = True   # an account an administrator creates must choose its own password before anything else works
    MANAGER_IDLE_MINUTES: int = 120           # a manager or administrator with no request for this long is signed out (their sessions end; they sign in again); 0 turns it off
    REFRESH_GRACE_SECONDS: float = 600.0      # a refresh token that was just replaced is still honoured this long (a sibling or idle tab); older reuse ends all sessions
    TESSDATA_DIR: Optional[Path] = None       # optional folder holding eng + chi_sim traineddata when Tesseract is installed where it cannot be extended
    NUDGE_SENDERS: str = ""                   # comma separated emails who may send nudges and milestone blasts (admins always may); empty = admins only
    NUDGE_PER_RECIPIENT_PER_HOUR: int = 3     # nudges one sender may send to one person per hour
    NUDGE_RATE_PER_HOUR: int = 10             # nudge requests one sender may make per hour
    LANDED_CURRENCIES: str = "USD"   # currency codes a landed cost sheet may use: US dollars only (the owner's decision); old sheets stay readable
    FORWARDER_DOMAINS: str = ""               # comma separated email domains of the freight forwarders whose weekly updates may move ETAs (empty: only a manager can apply a digest)
    INBOX_SIMULATION_ENABLED: bool = False    # POST /inbox/simulate makes a REAL order and vendor POs; off unless this is a test or demo system
    ENGINEER_APPROVERS: str = ""              # comma separated emails of the engineers who may approve Gate 1 / Gate 2; empty means nobody can approve until the owner sets it
    GROQ_API_KEY: str = ""
    LEAD_WEB_SEARCH: bool = False             # the optional people search (DuckDuckGo on linkedin.com) is OFF: it scrapes personal profiles and may not fit LinkedIn's terms; the owner decides
    ALLIED_GROQ_ZDR_CONFIRMED: bool = False   # the owner sets this to true only after turning on Zero Data Retention in the Groq console (Data Controls); the app cannot check it
    GROQ_BASE_URL: str = "https://api.groq.com/openai/v1"
    # Production models on Groq as of Oct 2026 (the Llama 3.x models were shut
    # down in Aug 2026). gpt-oss-120b supports strict JSON-schema answers.
    GROQ_TEXT_MODEL: str = "openai/gpt-oss-120b"
    # Used in order when GROQ_TEXT_MODEL has reached its daily free limit (Groq counts the limit per model).
    # Checked against Groq's rate-limit page on 2026-11-06: these three each have their own 1,000 requests and
    # 200K tokens a day. The older Llama models are no longer on the free plan.
    GROQ_FALLBACK_MODELS: str = "openai/gpt-oss-20b,qwen/qwen3.8-27b"
    # Reads scanned drawings. Preview on Groq: may change without notice.
    GROQ_VISION_MODEL: str = "qwen/qwen3.8-27b"
    GROQ_SPEECH_MODEL: str = "whisper-large-v3-turbo"
    # The chatbot's voice agent: speak a task, the agent does it, and replies in a short sentence.
    VOICE_AGENT_ENABLED: bool = True
    # Who speaks the reply: "browser" (the phone or desktop reads it aloud, free), or "" for text only.
    VOICE_SPOKEN_REPLY: str = "browser"
    # Spoken replies stay short; the full answer is on screen.
    VOICE_REPLY_MAX_WORDS: int = 45
    # gpt-oss thinks before it answers; its thinking counts against the
    # free tier's tokens-per-minute, so keep it short.
    GROQ_REASONING_EFFORT: str = "low"
    # When the main engine is rate limited or down, try this one instead
    # (e.g. "ollama" if a local model is installed). Blank = say AI is busy.
    AI_FALLBACK_PROVIDER: str = ""
    AI_TEXT_MODEL: str = "qwen2.5:7b"
    # Reads drawings as images. Blank = drawings are read from their text
    # layer only. e.g. `ollama pull qwen2.5vl:7b` then set it here.
    AI_VISION_MODEL: str = ""
    AI_CLAUDE_MODEL: str = "claude-opus-5-5"
    AI_TIMEOUT_SECONDS: float = 300.0
    # Ollama's default context is 4096 tokens and longer prompts are cut off
    # silently, which loses the end of a long email or drawing. 16384 fits a
    # multi-page drawing's text; lower it if the machine runs short of memory.
    AI_CONTEXT_TOKENS: int = 16384
    # Upper bound on one answer, so a rambling model cannot run for minutes.
    AI_MAX_OUTPUT_TOKENS: int = 2048
    # Below this confidence an AI result goes to a person, never straight through.
    AI_CONFIDENCE_THRESHOLD: float = 0.8
    # When on, inbound email is sorted and read by AI before the pattern parser.
    AI_EMAIL_TRIAGE_ENABLED: bool = False
    # Server-side transcription of recordings (phone calls). With
    # AI_PROVIDER=groq and a GROQ_API_KEY, Groq's Whisper is used. Otherwise
    # a local model: `pip install faster-whisper`, then e.g. "small". Blank =
    # off. Live dictation in the browser works without either.
    AI_WHISPER_MODEL: str = ""
    # The phone system posts transcripts to /ai/calls?token=<this>. Blank =
    # only signed-in operators can submit calls.
    PHONE_WEBHOOK_TOKEN: str = ""
    AI_GLOSSARY_PATH: Optional[Path] = None
    AI_GRADE_MAP_PATH: Optional[Path] = None

    # Monday.com v2 GraphQL
    MONDAY_API_URL: str = "https://api.monday.com/v2"
    MONDAY_API_KEY: str = ""
    # Pinned so a monday release cannot change response shapes underneath us.
    # Review quarterly against monday's version calendar.
    # 2024-01 (the old hardcoded value) and everything through 2025-01 have
    # been retired; 2026-07 is a supported release as of Oct 2026.
    MONDAY_API_VERSION: str = "2026-07"
    # Board updates are posted only when this is False AND an API key is set.
    # Previously this was tied to SAGE_SIMULATION_MODE, so going live on Sage
    # also silently started writing to the real board, and vice versa.
    MONDAY_SIMULATION_MODE: bool = True
    # Reads only. With this on (the default), no change of any kind is sent
    # to monday, even with simulation off: every GraphQL mutation is blocked
    # and logged in the client. Turn it off only for a test board.
    MONDAY_READ_ONLY: bool = True
    MONDAY_BOARD_ID: Optional[str] = None

    # Webhook authentication. monday does not HMAC-sign webhook bodies:
    #  - Webhooks created by a monday *app* (integration recipes, or the API
    #    with an app's OAuth token) carry an Authorization JWT signed with the
    #    app's Signing Secret -> set MONDAY_WEBHOOK_SECRET to that secret.
    #  - Plain board webhooks (Integrate -> Webhooks, or create_webhook with a
    #    personal token) carry no signature at all -> register the URL with a
    #    long random ?token=... and set MONDAY_WEBHOOK_TOKEN to the same value.
    # With neither configured the endpoint only accepts traffic outside
    # production (APP_ENV != "production").
    MONDAY_WEBHOOK_SECRET: str = ""
    MONDAY_WEBHOOK_TOKEN: str = ""

    # Event routing. Column ids and labels are board configuration, not code:
    # matching on substrings of whatever label changed ("SHIP" in label) meant
    # a label like "Not shipped yet" dispatched a shipment.
    MONDAY_STATUS_COLUMN_ID: str = "status"
    MONDAY_LABELS_CREATE_ORDER: str = "Ready for Sage,New Order"
    MONDAY_LABELS_RELEASE_PO: str = "Approved for Production,Send PO"
    MONDAY_LABELS_DISPATCH: str = "Shipped,Dispatched,Dispatched / Shipped"
    # A new item on the board creates an order only when this is on; most
    # teams create items before the PO details are filled in.
    MONDAY_CREATE_ORDER_ON_NEW_ITEM: bool = False
    # Optional column ids to read order details from. Blank falls back to the
    # item name convention "Customer - PO number - Item".
    MONDAY_CUSTOMER_COLUMN_ID: str = ""
    MONDAY_PO_COLUMN_ID: str = ""
    MONDAY_ITEM_COLUMN_ID: str = ""
    MONDAY_QTY_COLUMN_ID: str = ""
    MONDAY_ADDRESS_COLUMN_ID: str = ""
    # Write-back targets on the board. Blank skips that write.
    MONDAY_SO_COLUMN_ID: str = ""
    MONDAY_SYNC_STATUS_COLUMN_ID: str = ""
    # monday user id of the API token's owner. Events caused by our own
    # write-backs are ignored, which breaks the webhook -> write -> webhook loop.
    MONDAY_BOT_USER_ID: Optional[int] = None

    # Projects and milestones live on a monday board; Allied's system reads it
    # and does all the schedule checking and alerting. Two layouts:
    #   "subitems": each item is a project, its subitems are the milestones
    #   "groups":   each group is a project, its items are the milestones
    MONDAY_PROJECTS_BOARD_ID: str = ""
    MONDAY_PROJECTS_LAYOUT: str = "subitems"
    # Full re-read of every board: a safety net once change checks are on.
    PROJECTS_POLL_SECONDS: int = 14400
    # A one-call check of each board's last change; only changed boards are read.
    # 0 turns it off (then boards are only read every PROJECTS_POLL_SECONDS).
    MONDAY_CHANGE_CHECK_SECONDS: int = 900
    MONDAY_CHANGE_CHECK_OFF_HOURS_SECONDS: int = 3600
    # The full read goes one step at a time: a short pause between steps and between boards, so it never arrives as a burst. A limit from monday (HTTP 429)
    # starts one shared cool-down for every read; the boards screen shows the last saved copy meanwhile.
    MONDAY_STEP_PAUSE_SECONDS: float = 3.0
    MONDAY_BOARD_PAUSE_SECONDS: float = 1.0
    BOARDS_CACHE_PATH: str = ""            # blank = boards_cache.json beside the database file (the last good copy of the monday boards)
    PROJECT_OWNER_COLUMN_ID: str = "person"
    PROJECT_DUE_COLUMN_ID: str = "date"
    PROJECT_STATUS_COLUMN_ID: str = "status"
    MILESTONE_OWNER_COLUMN_ID: str = "person"
    MILESTONE_REVIEWER_COLUMN_ID: str = ""
    MILESTONE_DUE_COLUMN_ID: str = "date"
    MILESTONE_STATUS_COLUMN_ID: str = "status"
    # A checkbox column marking milestones that need design documents. Blank =
    # decided by name: milestones whose name contains one of these words.
    MILESTONE_SUBMISSION_COLUMN_ID: str = ""
    MILESTONE_SUBMISSION_KEYWORDS: str = "drawing,model,calc,submission,design package,design doc"
    MILESTONE_DONE_LABELS: str = "Done,Approved,Complete,Completed"
    MONDAY_REQUIRE_DRAWING_UPLOADS: bool = True  # set False in .env when legacy monday boards store drawings in monday chats rather than app uploads
    MONDAY_AUTO_SYNC_JOBS: bool = False          # True in Allied prod: automatically mirror every monday projects/orders item into stored JobDB as-is (read-only on monday)
    # Open, but waiting on someone else (the customer reviewing, work paused): shown, never chased.
    MILESTONE_HOLD_LABELS: str = "Paused,On Hold"
    # Tell owners (and leadership for unowned work) about open milestones with no due date or owner.
    MILESTONE_UNPLANNED_ALERTS: bool = True
    # Written back to the milestone's status column as submissions move.
    MILESTONE_SUBMITTED_LABEL: str = "Submitted"
    MILESTONE_APPROVED_LABEL: str = "Approved"
    MILESTONE_CHANGES_LABEL: str = "Changes requested"
    SUBMISSION_MAX_MB: int = 50
    MAX_REQUEST_MB: int = 60  # any request body over this is refused before it is read
    # Files that can be attached to an item or a comment (programs are refused whatever they are called).
    ATTACHMENT_EXTENSIONS: str = "pdf,dwg,dxf,step,stp,igs,iges,sldprt,sldasm,slddrw,xlsx,xlsm,xls,csv,docx,doc,pptx,txt,png,jpg,jpeg,tif,tiff,bmp,webp,zip"
    SUBMISSION_EXTENSIONS: str = "pdf,dwg,dxf,step,stp,igs,iges,sldprt,sldasm,slddrw,xlsx,xls,docx,doc,png,jpg,jpeg,zip"

    # Schedule rules (days are calendar days in BUSINESS_TZ).
    BUSINESS_TZ: str = "America/Chicago"
    DUE_SOON_DAYS: int = 2
    ESCALATE_AFTER_DAYS: int = 2
    REVIEW_WAIT_DAYS: int = 2
    SHIP_SLIP_DAYS: int = 3
    SHIP_SILENT_DAYS: int = 5          # no update while at sea
    SHIP_PORT_SILENT_DAYS: int = 2     # no update while sitting at the port
    # Demurrage runs roughly $75-300 a day once the port's free time ends.
    SHIP_FREE_TIME_WARN_DAYS: int = 2
    SCHEDULE_CHECK_SECONDS: int = 900
    # Freight forwarders' sending domains; their emails become shipment updates.
    FORWARDER_DOMAINS: str = ""

    # Working hours for business-day clocks (RFQ deadlines, vendor chasers).
    BUSINESS_DAY_START: int = 8
    BUSINESS_DAY_END: int = 17
    BUSINESS_HOLIDAYS: str = "2026-11-26,2026-11-27,2026-12-24,2026-12-25,2027-01-01,2027-05-31,2027-07-05,2027-09-06"

    # Vendor jobs: one item per vendor PO, read from a monday board (or added
    # here). Each needs a ship-by date worked back from the project due date:
    # due - transit (door to door) - buffer. The defaults are China to the US.
    MONDAY_VENDOR_BOARD_ID: str = ""
    VENDOR_VENDOR_COLUMN_ID: str = ""      # text, dropdown or connect-boards; blank = group title
    VENDOR_PROJECT_COLUMN_ID: str = ""     # connect-boards column to the projects board
    VENDOR_PO_COLUMN_ID: str = ""
    VENDOR_DESCRIPTION_COLUMN_ID: str = ""  # added after the item name (Allied: the item name is the customer)
    VENDOR_OWNER_COLUMN_ID: str = ""
    VENDOR_STATUS_COLUMN_ID: str = ""
    VENDOR_ORDERED_COLUMN_ID: str = ""     # PO placed
    VENDOR_REQUESTED_COLUMN_ID: str = ""   # ship date Allied asked for
    VENDOR_ACK_COLUMN_ID: str = ""         # vendor confirmed the PO
    VENDOR_PROMISED_COLUMN_ID: str = ""    # vendor's current promised ship date
    VENDOR_SHIPPED_COLUMN_ID: str = ""     # actually shipped / ready
    VENDOR_LEAD_DAYS_COLUMN_ID: str = ""   # vendor's quoted lead time in days
    VENDOR_MODE_COLUMN_ID: str = ""        # Sea / Air / Truck
    # The customer's date, for jobs not linked to a project: a date column, or
    # a start date column plus a number of weeks (Allied: Vendor PO Issued + Cust Lead).
    VENDOR_CUSTOMER_DUE_COLUMN_ID: str = ""
    VENDOR_CUSTOMER_FROM_COLUMN_ID: str = ""
    VENDOR_CUSTOMER_WEEKS_COLUMN_ID: str = ""
    # True: the customer's date is delivery, so transit is taken off. False: it is the ship date.
    VENDOR_CUSTOMER_DUE_IS_DELIVERY: bool = True
    # Only items in these groups are open vendor work; other groups count as shipped. Blank = all.
    VENDOR_OPEN_GROUPS: str = ""
    VENDOR_DONE_LABELS: str = "Shipped,Done,Complete,Received"
    VENDOR_TRANSIT_DAYS_SEA: int = 45      # vendor door to US customer: ~5-6 weeks West Coast, 7-9 East
    VENDOR_TRANSIT_DAYS_AIR: int = 10
    VENDOR_TRANSIT_DAYS_TRUCK: int = 5
    # Vendors that ship within the US, by the name used on the board. With no mode
    # column on the board, these get truck transit and every other vendor gets sea.
    VENDOR_DOMESTIC_VENDORS: str = ""
    VENDOR_BUFFER_DAYS: int = 7            # safety margin before the need date
    VENDOR_ACK_BUSINESS_DAYS: int = 2      # PO not confirmed after this: chase
    VENDOR_CHECKIN_DAYS: int = 7           # ask the vendor to reconfirm this long before the ship date
    VENDOR_FOLLOWUP_DAYS: int = 30         # not shipped this long after its PO (no quoted lead time): follow the vendor up
    TIME_SAVED_SHOW_MINUTES: bool = False   # minutes are an invented estimate: off by default, the answer lists the steps prepared instead
    TIME_SAVED_KEEP_SECONDS: float = 120.0   # the manager's time-saved figure is kept this long (0 = always fresh); a cold build runs in the background
    TIME_SAVED_WAIT_SECONDS: float = 1.5     # how long a call waits for a cold time-saved build before leaving the figure out
    TODAY_CACHE_SECONDS: int = 20           # Today and the needs-you count are served from the last good answer for this long (0 = off); a fresh one is built in the background
    TODAY_AFTER_WRITE_SECONDS: float = 1.0  # after a write the next Today call waits this long for a fresh build; slower than that it serves the last good answer marked stale
    TODAY_FIRST_BUILD_SECONDS: float = 2.5  # the first build of a person's Today gets this long before the answer says "still loading" (partial) instead of waiting
    VENDOR_DEPOSIT_CHASE_DAYS: int = 3     # a vendor that starts only after the deposit: chase this many days after the PO if it is unpaid
    VENDOR_HISTORY_MIN_JOBS: int = 5       # fewer shipped jobs: plan on quote + 20%
    VENDOR_OTD_TARGET: float = 0.95

    # Autopilot: what Allied's system does on its own, on a timer. Each play is
    # off, suggest (anything sent outside Allied waits for a person to confirm
    # it) or auto (done straight away; email still goes out only when sending
    # is switched on). Nothing is ever written to monday by these plays.
    AUTOPILOT_ENABLED: bool = True
    AUTOPILOT_MODES: str = "rfq_board=auto,orders_watch=auto,vendor_chaser=suggest,rfq_vendor_chaser=suggest,quote_followup=suggest"
    AUTOPILOT_SECONDS: int = 3600
    AUTOPILOT_DRAFT_HOURS: int = 72          # drafts waiting for a person expire after this
    # Event-driven reactions (things that happen, not the timer), each off / suggest / auto.
    AUTOPILOT_REACTIONS: str = ("rfq_acknowledge=suggest,rfq_ask_vendors=suggest,rfq_won=auto,"
                                "order_shipped=auto,order_photos=auto,vendor_late_chase=suggest")
    AUTOPILOT_EVENTS_ASYNC: bool = True      # reactions run in the background, never slowing the request
    # Drafts people must have sent or cancelled before the scorecard gives advice on an automation.
    AUTOPILOT_SCORECARD_MIN: int = 5
    # Each new draft is pushed to the ntfy topic with Send / Review buttons (when push is set up).
    # The buttons need APP_BASE_URL to be an address the phone can reach (not localhost).
    AUTOPILOT_PUSH_DRAFTS: bool = True
    # Customer RFQ form (/api/v1/rfqs/form): a shared token the form page sends; empty switches the form off.
    RFQ_FORM_TOKEN: str = ""
    RFQ_FORM_PER_HOUR: int = 10
    # Who confirms drafts: "management" (the reviewers below) or "owner" (the job's owner when
    # it has one, else the reviewers).
    AUTOPILOT_REVIEW_BY: str = "management"
    AUTOPILOT_REVIEWER_EMAILS: str = ""      # blank = leadership on the Alerts screen, else ADMIN_EMAIL
    # Vendor contacts, as name=email pairs, for names on the boards ("HELEN=helen@...").
    # Names are also matched against the vendor master (id, name, or the part before @).
    VENDOR_EMAILS: str = ""
    # Contact names used on the boards in place of the vendor, as NAME=VENDOR pairs
    # (Open RFQs lists "KWS (Max)" and "Eutectic (Vicki)"; 2026 Orders writes MAX).
    VENDOR_ALIASES: str = ""
    # Boards shown in the app as they are, with no tracking logic (history, logs), and
    # monday Docs whose tables are shown the same way. Read only, like every board.
    MONDAY_REFERENCE_BOARD_IDS: str = ""
    MONDAY_DOC_IDS: str = ""
    # The monday Open RFQs board, read into the RFQ tracker. Columns by id or title.
    MONDAY_RFQ_BOARD_ID: str = ""
    RFQ_BOARD_CUSTOMER_COLUMN_ID: str = "Customer"
    RFQ_BOARD_STATUS_COLUMN_ID: str = "Status"
    RFQ_BOARD_VENDORS_COLUMN_ID: str = "Bidding vendors"
    RFQ_BOARD_NOTES_COLUMN_ID: str = "Notes"
    # The status a new row starts with on the Open RFQs board ("" = leave it empty). Must be a label that exists there.
    RFQ_BOARD_NEW_STATUS_LABEL: str = ""
    RFQ_BOARD_FOLLOWUP_COLUMN_ID: str = "Last follow up"
    RFQ_BOARD_STATUS_MAP: str = ("waiting on vendor quote=WAITING_VENDOR,waiting on freight=WAITING_VENDOR,"
                                 "waiting on drawing=CLARIFYING,need quote checked=PRICING,need markup=PRICING,"
                                 "need revised quote=PRICING,stuck=ACKNOWLEDGED")
    QUOTE_FOLLOWUP_DAYS: str = "2,7"         # working days after a quote is sent
    # Orders board (MONDAY_VENDOR_BOARD_ID) watch: unpaid orders and vendor photos waiting.
    ORDERS_PAYMENT_GROUPS: str = "Payment"
    ORDERS_PAYMENT_STATUS_COLUMN_ID: str = "Payment Status"
    ORDERS_PAID_LABELS: str = "Paid in Full"
    ORDERS_PHOTO_LABELS: str = "EXPECTING PICS,NEED PICS APPROVED"

    # Customer RFQs. The clock starts when the request arrives and counts
    # business hours; waiting on a vendor's price still counts.
    RFQ_ACK_BUSINESS_HOURS: int = 4
    RFQ_QUOTE_DAYS_SIMPLE: int = 1         # repeat or catalogue parts
    RFQ_QUOTE_DAYS_STANDARD: int = 2
    RFQ_QUOTE_DAYS_COMPLEX: int = 5        # new design or vendor pricing needed
    RFQ_VENDOR_CHASE_DAYS: int = 2         # business days waiting on a vendor price before a chaser
    RFQ_VENDOR_ESCALATE_DAYS: int = 4
    RFQ_TEAM_EMAILS: str = ""              # who is told about new RFQs; blank = leadership

    # Assistant (the chat widget). It reads through tools and only proposes
    # changes; a person confirms each one. MCP servers add third-party tools:
    # a JSON list of {"name", "url", "headers": {...}, "read_only_tools": [...], "min_role"}.
    # Header values written as "env:NAME" are read from that environment variable.
    ASSISTANT_ENABLED: bool = True
    ASSISTANT_MAX_STEPS: int = 8             # a multi-part task chains several tools
    ASSISTANT_MAX_PROPOSALS: int = 5         # changes queued for one confirmation in a turn
    ASSISTANT_RESULT_CHARS: int = 4000
    ASSISTANT_HISTORY_MESSAGES: int = 10
    ASSISTANT_ACTION_TTL_MINUTES: int = 15
    ASSISTANT_MCP_SERVERS: str = ""

    # Notifications. The in-app inbox always gets every alert; email, text
    # and push are deliveries of it.
    LEADERSHIP_EMAILS: str = ""
    SHIPMENT_QUIET_DAYS: int = 7             # a shipment with no forwarder update for this many days gets a "Quiet N days: ask the forwarder" sentence
    NOTIFY_COOLDOWN_HOURS: int = 24
    NOTICE_AUTOCLOSE_DAYS: int = 14           # an open information-only alert older than this closes itself (0 = never); housekeeping inside the app only
    DIGEST_HOUR: int = 7
    # Texts and pushes wait until morning in these hours unless critical.
    QUIET_HOURS_START: int = 21
    QUIET_HOURS_END: int = 7
    QUIET_WEEKENDS: bool = True
    APP_BASE_URL: str = "http://localhost:3000"
    SMS_PROVIDER: str = ""  # "" (off) or "twilio"
    TWILIO_ACCOUNT_SID: str = ""
    TWILIO_AUTH_TOKEN: str = ""
    TWILIO_FROM: str = ""
    # Email-to-text gateways are gone (AT&T shut its down June 2025; Verizon by
    # March 2027), so texts need Twilio with A2P 10DLC or toll-free verification.
    # Free phone push via ntfy (ntfy.sh or self-hosted) is the cheaper default.
    NTFY_URL: str = ""
    NTFY_TOPIC: str = ""
    NTFY_TOKEN: str = ""
    EXPECTED_ADMIN_COUNT: int = 3   # how many administrators the owner expects (Athish, Doug, and Karissa since 4 Dec); the staff import warns above this
    EXPECTED_ADMIN_NAMES: str = "Athish, Doug and Karissa"   # shown in that warning
    API_DOCS_ENABLED: Optional[bool] = None   # /docs, /redoc, /openapi.json. Blank = on for local/dev, OFF when APP_ENV=production. True/False forces it.
    PUBLIC_FUNNEL: bool = False     # set True when the app is reachable from the internet (Tailscale Funnel or similar); the System page then insists on APP_ENV=production
    QUICK_LINK_KEY: str = ""# signs the phone approval links; blank uses JWT_SECRET_KEY. Set it to a separate random value (links already sent keep working until they lapse)

    # Inbox processing. Events are persisted before they are acknowledged and
    # retried with exponential backoff; after the last attempt they are parked
    # as DEAD and raised in the exceptions queue.
    WEBHOOK_MAX_ATTEMPTS: int = 6
    WEBHOOK_RETRY_BASE_SECONDS: int = 30
    WEBHOOK_SWEEP_SECONDS: int = 20
    # Allied's system, not monday, runs every automation; monday only holds
    # the job data. The board reader checks the trigger column this often
    # through the API (3600s = 24 calls a day of the 1,000 allowed on the
    # cheaper plans) and spends no monday automation or integration actions.
    # Webhooks stay optional for instant reactions. 0 turns the reader off.
    MONDAY_POLL_SECONDS: int = 3600

    # Sage 50 US Accounting (ODBC & COM SDK)
    SAGE_ODBC_DSN: str = "Peachtree"
    SAGE_COMPANY_PATH: str = r"C:\Sage\Peachtree\Company\AlliedWelding"
    SAGE_USER: str = "allied_api"
    SAGE_PASSWORD: str = ""
    # Connect to the Sage 50 company on this machine (ODBC reads). Off, the
    # supported mode, means Sage is reached through import files only. Direct
    # writes are not built, so leave this off until the Sage-PC helper exists.
    SAGE_LIVE_CONNECTION: bool = False
    # Old name for the inverse of SAGE_LIVE_CONNECTION, still honoured when set.
    SAGE_SIMULATION_MODE: bool = True

    # JWT Authentication
    JWT_SECRET_KEY: str = "allied_enterprise_jwt_secret_2026"
    JWT_ALGORITHM: str = "HS256"
    JWT_ACCESS_TOKEN_EXPIRE_MINUTES: int = 480  # 8-hour workday
    JWT_REFRESH_TOKEN_EXPIRE_DAYS: int = 30

    # Serves authenticated endpoints as ADMIN when no token is supplied.
    # Deliberately separate from DEBUG so the development default never
    # disables authentication. Must stay False outside a local workstation.
    AUTH_DEV_BYPASS: bool = False

    # Pre-seeded Admin Credentials
    # Proxies in front of the app whose X-Forwarded-For entries are believed (only the Docker network by default, never the office LAN: list the proxy's own address range here if Docker uses another).
    TRUSTED_PROXY_NETS: str = "172.16.0.0/12,127.0.0.0/8"
    ADMIN_EMAIL: str = "admin@alliedweldingsystems.com"
    ADMIN_PASSWORD: str = "AlliedEnterprise2026!"
    ADMIN_FULL_NAME: str = "Allied System Administrator"

    # Demo fixtures (sample inbox emails, sample reconciliations, sample NCR).
    # Seeding runs real orchestration and writes real records, so it is opt-in.
    SEED_DEMO_DATA: bool = False

    # Business & Compliance Rules
    MIN_GROSS_MARGIN_PCT: float = 15.0
    DEFAULT_BLIND_SHIPPING: bool = True
    DEFAULT_KERF_WIDTH: float = 0.125  # 1/8" saw kerf
    SIMULATION_LATENCY_MS: int = 15

    # Multi-Facility Configuration
    FACILITIES: dict = {
        "HQ": {"name": "Allied Welding HQ", "city": "Lanett", "state": "AL", "country": "USA", "currency": "USD"},
        "EDMONTON": {"name": "Allied Canada Yard", "city": "Edmonton", "province": "AB", "country": "CAN", "currency": "CAD"},
        "ZIBO": {"name": "Zibo Supereal Industrial", "city": "Zibo", "province": "Shandong", "country": "CHN", "currency": "CNY"},
    }
    DEFAULT_FACILITY: str = "HQ"

    # Multi-Currency (USD / CAD / CNY)
    SUPPORTED_CURRENCIES: list = ["USD"]      # everything at Allied is in US dollars
    DEFAULT_CURRENCY: str = "USD"
    FX_RATES: dict = {"USD": 1.0, "CAD": 1.36, "CNY": 7.24}  # Baseline rates, updated operationally
    # Live rates from a free public service (no key, no Allied data sent). The two fixed rates below are used when it is off or down.
    # Whose-turn-it-is chasing, in working days since the ball moved: remind whoever holds it, then tell the owner, then leadership.
    # How changes to monday are made. "manual": every change the app wants to make is STAGED and nothing is sent until a person pushes
    # (like git). "auto": changes are sent as they happen. Either way nothing is sent while MONDAY_READ_ONLY is on.
    # What happens when an order is released for production ("Send PO" on the board): "suggest" (default) queues the purchase order
    # email to the vendor as a draft for a person to approve; "auto" sends it at once, as before.
    VENDOR_PO_MODE: str = "suggest"
    BACKUP_RETRY_MINUTES: int = 15            # after a failed backup (or a checked one that could not be copied yet) the next try is this many minutes later
    BACKUP_ENABLED: bool = True          # a consistent copy of the database every BACKUP_EVERY_HOURS, checked by opening it
    BACKUP_EVERY_HOURS: int = 24
    BACKUP_KEEP_DAYS: int = 14
    BACKUP_KEEP_MIN: int = 7             # the newest this many are never removed, however old
    BACKUP_DIR: str = ""                 # blank = a "backups" folder beside the database
    BACKUP_COPY_ALLOW_SYNCED: bool = False  # True lets BACKUP_COPY_DIR be a cloud-synced folder (OneDrive, Dropbox ...): the copy holds the whole database
    BACKUP_COPY_DIR: str = ""            # a second location (another disk or a share you control) every checked backup is also copied to; blank = not set up. The copy holds the WHOLE database including logins, so not a cloud-synced folder
    VENDOR_DEFAULT_OWNER_EMAILS: str = ""   # comma list: who a vendor job with no owner is handed to (the first one is named in the late-vendor draft). Blank = today's behaviour; the owner fills it in (Athish or Doug)
    LITESTREAM_REPLICA_DIR: str = ""     # where the optional Litestream sidecar keeps its near-live copy of the database (a folder on another disk or a share, mounted read-only into the backend); blank = no replica set up
    LITESTREAM_MAX_AGE_MINUTES: int = 15 # the replica is called behind when nothing new reached it for this long
    DRAWING_SECOND_OPINION: bool = False  # OFF: lets an optional offline drawing reader (eDOCr2, if installed) give a "second opinion, not checked" next to the normal reader. Never saved as fact, never sent anywhere
    OCR_ENGINE: str = "docling"          # "docling" reads page pictures with Docling when it is installed (Tesseract takes over if it is not, or reads nothing); "tesseract" uses Tesseract only. Redaction painting always uses Tesseract word boxes
    BOARD_STALE_DAYS: int = 14           # an open item whose status has not changed for this long is called stale
    # Numbers the app hands out start above these, so they can never clash with numbers the accountant already used in Sage 50.
    PO_NUMBER_FLOOR: int = 0
    # A warning (never a block) appears on a job when the customer's price leaves less than this share of it after the vendor's price. 0 = warn only on a loss.
    MIN_MARGIN_PCT: float = 0.0
    # A purchase order whose lines add up to more than this can only be approved by an ADMIN, not a MANAGER. 0 = no limit.
    TIME_SAVED_MINUTES: str = '{"ask_vendors": 10, "vendor_prices": 10, "freight_quote": 10, "quote_sheet": 20, "customer_quote": 15, "packing_list": 10, "sales_order": 15, "purchase_order": 20, "order_info_sheet": 15, "track_in_monday": 5}'   # about how many minutes of typing each checklist step takes by hand (an estimate the owner can change)
    APPROVE_CONFIRM_ABOVE: float = 0.0                           # a purchase order above this amount asks for a second look before the one-click approve (0 = off)
    REQUIRE_CUSTOMER_PO_BEFORE_VENDOR_PO: bool = True            # Karissa's order: the customer's PO first; a manager may go ahead with a written reason (audited)
    PO_APPROVAL_LIMIT: float = 0.0
    # Board people -> email, as JSON {"Name": "email"}. Anyone not found here or in the staff contacts gets a placeholder address that never receives mail.
    OWNER_EMAILS: str = ""
    SO_NUMBER_FLOOR: int = 0
    MONDAY_PUSH_MODE: str = "manual"
    MONDAY_STAGE_DAYS: int = 30        # a staged change nobody pushed for this long expires: monday will have moved on
    BALL_NUDGE_DAYS: int = 2
    BALL_ESCALATE_DAYS: int = 4
    BALL_LEADERSHIP_DAYS: int = 7
    FX_LIVE_RATES: bool = True
    FX_URL: str = "https://api.frankfurter.dev/v1/latest"
    FX_CACHE_HOURS: int = 12
    CAD_TO_USD_RATE: float = 0.735  # 1 CAD ~ 0.735 USD
    CNY_TO_USD_RATE: float = 0.138  # 1 CNY ~ 0.138 USD

    # Outbound Webhooks (Slack / Teams Notifications)
    SLACK_WEBHOOK_URL: str = ""
    TEAMS_WEBHOOK_URL: str = ""

    # Outbound Email (purchase orders, dispute letters, repricing RFQs).
    # Sending is off by default and stays off until a host is configured AND
    # EMAIL_SEND_ENABLED is set. Every draft is still recorded either way, so
    # turning this on changes who sees the mail, never whether it was produced.
    # FedEx parcel prices (Ground and Express). Prices only: nothing is booked or bought. Get the id and
    # secret from a project on developer.fedex.com; try "sandbox" first.
    FEDEX_ENABLED: bool = False
    FEDEX_ENV: str = "sandbox"                 # sandbox or production
    FEDEX_CLIENT_ID: str = ""
    FEDEX_CLIENT_SECRET: str = ""
    FEDEX_ACCOUNT_NUMBER: str = ""
    FEDEX_SHIPPER_POSTAL: str = ""             # where Allied ships from
    FEDEX_SHIPPER_STATE: str = ""
    FEDEX_SHIPPER_CITY: str = ""
    FEDEX_SHIPPER_COUNTRY: str = "US"
    CARRIER_RATE_STALE_DAYS: int = 30          # a rate-card price not checked for this long is flagged "confirm before booking"
    FEDEX_DEFAULT_WEIGHT_LBS: float = 50.0     # used when an order's weight isn't known
    SMTP_HOST: str = ""
    SMTP_PORT: int = 587
    SMTP_USERNAME: str = ""
    SMTP_PASSWORD: str = ""
    SMTP_USE_TLS: bool = True
    EMAIL_FROM: str = "operations@alliedweldingsystems.com"
    EMAIL_REPLY_TO: str = ""
    EMAIL_SEND_ENABLED: bool = False
    # Nothing leaves the building while this holds an address: every message is
    # redirected here instead of to the supplier. Set it during pilot runs.
    EMAIL_REDIRECT_ALL_TO: str = ""

    # Inbound mailbox polling (zero-touch order intake).
    # Off by default; the daemon's logic runs regardless when an email is
    # handed to it over the API.
    IMAP_HOST: str = ""
    IMAP_PORT: int = 993
    IMAP_USERNAME: str = ""
    IMAP_PASSWORD: str = ""
    IMAP_USE_SSL: bool = True
    IMAP_FOLDER: str = "INBOX"
    # Every folder to read, comma-separated (e.g. "INBOX,[Gmail]/Sent Mail"); blank = IMAP_FOLDER.
    IMAP_FOLDERS: str = ""
    # How far back each read looks, and how new a message must be to be acted on. Older ones
    # (the backlog on first start) are only logged, so they can't raise orders or RFQs today.
    IMAP_LOOKBACK_DAYS: int = 3
    IMAP_ACT_ON_HOURS: int = 24
    # Allied's own domains: mail from them is "internal". Blank = the domain of EMAIL_FROM.
    MAIL_OUR_DOMAINS: str = ""
    # Domains customers order from, besides the one on their record: "domain=customer_id" for one
    # customer (knaufinsulation.com=10148), or a bare domain for any. An order email from any other
    # domain is held for a person instead of raised.
    ORDER_TRUSTED_SENDER_DOMAINS: str = ""
    # Extra or replacement topic tags, JSON {"tag": ["keyword", ...]} (a "re:" prefix makes it a regex).
    MAIL_TAG_RULES: str = ""
    # Senders or domains whose mail is logged quietly as noise (e.g. "monday.com,linkedin.com").
    MAIL_QUIET_SENDERS: str = ""
    # Sorted mail that alerts at once; the rest that needs a person goes in the daily summary.
    MAIL_ALERT_NOW: str = "complaint,delivery_question,urgent"
    IMAP_POLL_ENABLED: bool = False
    IMAP_POLL_SECONDS: int = 120
    # Messages are marked seen once ingested so a restart does not re-process
    # the inbox. Order creation is idempotent on the customer PO number, so a
    # duplicate would be rejected anyway -- this just avoids the noise.
    IMAP_MARK_SEEN: bool = True

    # Predictive wear.
    # Service life is learned from Allied's own reorder history once there are
    # enough repeat purchases; below this many observations the catalogue's
    # published figure is used instead.
    WEAR_MIN_OBSERVATIONS: int = 2
    WEAR_WARNING_PCT: float = 75.0
    WEAR_CRITICAL_PCT: float = 95.0

    # Database
    # Opening a SQLite database on a network share risks corruption, so it is
    # refused at startup unless this is explicitly set.
    ALLOW_NETWORK_DB: bool = False
    DATABASE_URL: str = ""  # Auto-resolved to sqlite:///data/allied_enterprise.db

    # Browser origins allowed to call the API, comma-separated.
    # A wildcard is not permitted here: it cannot be combined with credentialed
    # requests, and the API now carries bearer tokens.
    CORS_ALLOWED_ORIGINS: str = "http://localhost:3000,http://127.0.0.1:3000"

    # Directory Paths
    BASE_DIR: Path = Path(__file__).resolve().parent.parent
    DATA_DIR: Path = BASE_DIR / "app" / "data"
    OUTPUT_DIR: Path = BASE_DIR / "output"
    DB_DIR: Path = BASE_DIR / "data"
    MASTER_ITEMS_PATH: Path = DATA_DIR / "master_items.csv"
    MASTER_CUSTOMERS_PATH: Path = DATA_DIR / "master_customers.csv"
    MASTER_VENDORS_PATH: Path = DATA_DIR / "master_vendors.csv"
    ALIAS_DICT_PATH: Path = DATA_DIR / "alias_dictionary.json"

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        env_ignore_empty=True,  # KEY= in .env means "use the default", not an empty value
        extra="ignore",
        case_sensitive=False,
    )


    @staticmethod
    def label_set(raw: str) -> set:
        """Parses a comma-separated label list into a case-folded set."""
        return {part.strip().casefold() for part in (raw or "").split(",") if part.strip()}

    @property
    def sage_live(self) -> bool:
        """True when connected to the Sage company on this machine (see SAGE_LIVE_CONNECTION)."""
        if "SAGE_LIVE_CONNECTION" in self.model_fields_set:
            return self.SAGE_LIVE_CONNECTION
        if "SAGE_SIMULATION_MODE" in self.model_fields_set:
            return not self.SAGE_SIMULATION_MODE
        return self.SAGE_LIVE_CONNECTION

    @property
    def is_production(self) -> bool:
        return (self.APP_ENV or "").strip().lower() in {"production", "prod"}

    @model_validator(mode="after")
    def _warn_if_the_today_cache_is_off_in_production(self):
        if self.is_production and float(self.TODAY_CACHE_SECONDS or 0) <= 0:
            import warnings

            warnings.warn("TODAY_CACHE_SECONDS is 0 in production: every Today, Chase and header call builds its own answer (seconds on a big database). Remove the setting or use a value above 0 (the default is 20).", stacklevel=2)
        return self

    @field_validator("API_DOCS_ENABLED", mode="before")
    @classmethod
    def _blank_docs_switch_is_automatic(cls, v):
        return None if isinstance(v, str) and not v.strip() else v

    @property
    def api_docs_on(self) -> bool:
        """The /docs, /redoc and /openapi.json pages: on for local/dev/tests, off in production (or a production-like name) unless API_DOCS_ENABLED is set to true."""
        if self.API_DOCS_ENABLED is not None:
            return bool(self.API_DOCS_ENABLED)
        e = (self.APP_ENV or "").strip().lower()                                          # production, or a name that plainly means it (production-eu, prod-1, production_2, live)
        return not (self.is_production or e == "live" or bool(_re.fullmatch(r"(production|prod)[-_ ]?(\d+|[a-z]{2})", e)))

    # Values shipped in this file or in .env.example. A production server
    # still using one of them would be signing tokens with a public key.
    _SHIPPED_SECRETS = {
        "SECRET_KEY": {
            "allied_universal_bridge_default_key",
            "allied_super_secret_bridge_key_change_in_production",
        },
        "JWT_SECRET_KEY": {
            "allied_enterprise_jwt_secret_2026",
            "change_me_to_a_long_random_string",
        },
        "ADMIN_PASSWORD": {
            "AlliedEnterprise2026!",
            "change_me_before_deploying",
        },
    }

    def insecure_secrets(self) -> list:
        """Names of secrets that are empty or still a shipped default."""
        insecure = []
        for name, shipped in self._SHIPPED_SECRETS.items():
            value = (getattr(self, name, "") or "").strip()
            if not value or value in shipped:
                insecure.append(name)
        return insecure

    def assert_production_secrets(self) -> None:
        """Refuses to run in production with default or empty secrets."""
        if not self.is_production:
            return
        if self.AUTH_DEV_BYPASS:
            raise RuntimeError("Refusing to start in production: AUTH_DEV_BYPASS is on, which lets anyone in without signing in.")
        insecure = self.insecure_secrets()
        if insecure:
            raise RuntimeError(
                "Refusing to start in production: "
                + ", ".join(insecure)
                + " must be set to unique values in the environment (they are empty "
                "or still the shipped defaults)."
            )

    @property
    def monday_live(self) -> bool:
        """True only when board writes will actually reach monday.com."""
        return bool(self.MONDAY_API_KEY) and not self.MONDAY_SIMULATION_MODE

    def cors_origins(self) -> list:
        """Parses CORS_ALLOWED_ORIGINS into a list, rejecting the wildcard."""
        origins = [o.strip() for o in (self.CORS_ALLOWED_ORIGINS or "").split(",") if o.strip()]
        return [o for o in origins if o != "*"]


settings = Settings()

# Ensure directories exist
settings.DATA_DIR.mkdir(parents=True, exist_ok=True)
settings.OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
