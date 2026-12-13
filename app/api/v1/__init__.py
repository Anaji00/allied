"""API v1 router configuration."""

from fastapi import APIRouter
from app.api.v1.endpoints import (
    ai,
    ai_suggest,
    assistant,
    auth,
    automation,
    audit,
    cache,
    compliance,
    coordination,
    csv_import,
    admin as admin_ep,
    desk as desk_ep,
    money as money_ep,
    payments as payments_ep,
    landed_cost as landed_cost_ep,
    nudges as nudges_ep,
    guide as guide_ep,
    extract as extract_ep,
    pipelines as pipelines_ep,
    documents,
    eng_notes,
    exceptions,
    ball,
    language,
    carriers,
    files,
    search,
    monday_push,
    board_edit,
    actions,
    create,
    records,
    book,
    accounts,
    contacts,
    my_day,
    calls,
    conversations,
    drawings,
    exports,
    updates,
    workspace,
    forms,
    fedex,
    health,
    fx,
    quote_sheets,
    follow_ups,
    billing,
    leader,
    retire,
    old_quotes,
    price_requests,
    quality_log,
    reminders,
    inbound_email,
    jobs,
    me,
    packets,
    purchase_orders,
    leads,
    database_check,
    follow,
    organize,
    secretary,
    mail,
    orders,
    packing_slips,
    rag_chat,
    reconciliation,
    sage_export,
    sage_import,
    sales,
    webhooks,
)

api_v1_router = APIRouter()

api_v1_router.include_router(health.router, prefix="/health", tags=["Health & Diagnostics"])
api_v1_router.include_router(fx.router, prefix="/fx", tags=["Exchange rates"])
api_v1_router.include_router(ai_suggest.router, prefix="/ai", tags=["AI suggestions"])
api_v1_router.include_router(quote_sheets.router, prefix="/quote-sheets", tags=["Quote sheets"])
api_v1_router.include_router(follow_ups.router, prefix="/follow-ups", tags=["Follow-ups"])
api_v1_router.include_router(leader.router, prefix="", tags=["Leader and secretary pages"])
api_v1_router.include_router(reminders.router, prefix="/reorder-reminders", tags=["Reorder reminders"])
api_v1_router.include_router(price_requests.router, prefix="/vendor-price-requests", tags=["Ask vendors for a price"])
api_v1_router.include_router(billing.router, prefix="/billing", tags=["Unbilled work and cash"])
api_v1_router.include_router(retire.router, prefix="/retire", tags=["Retire test records"])
api_v1_router.include_router(old_quotes.router, prefix="/quotes", tags=["Old quotes: chase, close or keep"])
api_v1_router.include_router(quality_log.router, prefix="/quality-events", tags=["Defect, remake and credit log"])
api_v1_router.include_router(automation.router, prefix="/automation", tags=["Automation Status"])
api_v1_router.include_router(auth.router, prefix="/auth", tags=["Authentication & RBAC"])
api_v1_router.include_router(audit.router, prefix="/audit", tags=["Immutable Audit Trail"])
api_v1_router.include_router(orders.router, prefix="/orders", tags=["Orders & Transactions"])
api_v1_router.include_router(documents.router, prefix="/documents", tags=["Document Scanning & OCR"])
api_v1_router.include_router(inbound_email.router, prefix="/inbox", tags=["Autonomous Inbound Email"])
api_v1_router.include_router(reconciliation.router, prefix="/reconciliation", tags=["Vendor Bill 3-Way Reconciliation"])
api_v1_router.include_router(sage_export.router, prefix="/sage/export", tags=["Sage 50 ERP CSV Export"])
api_v1_router.include_router(sage_import.router, prefix="/sage-import", tags=["Sage 50 import files"])
api_v1_router.include_router(pipelines_ep.router, prefix="/pipelines", tags=["Shipment Pipelines"])
api_v1_router.include_router(extract_ep.router, tags=["Less typing"])
api_v1_router.include_router(guide_ep.router, tags=["Guide"])
api_v1_router.include_router(nudges_ep.router, prefix="/nudges", tags=["Nudges"])
api_v1_router.include_router(landed_cost_ep.router, prefix="/landed-cost", tags=["Landed Cost"])
api_v1_router.include_router(money_ep.router, prefix="/money", tags=["Money"])
api_v1_router.include_router(admin_ep.router, prefix="/admin", tags=["Admin"])
api_v1_router.include_router(admin_ep.money_router, prefix="", tags=["Money"])
api_v1_router.include_router(admin_ep.notifications_router, prefix="/notifications", tags=["Notifications"])
api_v1_router.include_router(desk_ep.today_router, prefix="/today", tags=["Desk"])
api_v1_router.include_router(desk_ep.snippets_router, prefix="/snippets", tags=["Desk"])
api_v1_router.include_router(desk_ep.bulk_router, prefix="/bulk", tags=["Desk"])
api_v1_router.include_router(desk_ep.quiet_router, prefix="/quiet-customers", tags=["Desk"])
api_v1_router.include_router(desk_ep.handoff_router, prefix="/hand-offs", tags=["Desk"])
api_v1_router.include_router(desk_ep.duplicates_router, prefix="/duplicates", tags=["Desk"])
api_v1_router.include_router(desk_ep.vendor_list_router, prefix="/vendor-list", tags=["Desk"])
api_v1_router.include_router(desk_ep.customers_router, prefix="/customers", tags=["Desk"])
api_v1_router.include_router(payments_ep.router, prefix="/payments", tags=["Vendor Payments"])
api_v1_router.include_router(payments_ep.gates_router, prefix="/gates", tags=["Engineer Gates"])
api_v1_router.include_router(payments_ep.redaction_router, prefix="/redaction", tags=["Customer Redaction"])
api_v1_router.include_router(csv_import.router, prefix="/csv", tags=["Master Data & Batch Order CSV Imports"])
api_v1_router.include_router(exceptions.router, prefix="/exceptions", tags=["Operations Exceptions Queue"])
api_v1_router.include_router(leads.router, prefix="/leads", tags=["Lead Generation & Sales Agent"])
api_v1_router.include_router(rag_chat.router, prefix="/chat", tags=["Enterprise AI Knowledge Copilot"])
api_v1_router.include_router(cache.router, prefix="/cache", tags=["Agent Fast Memory Cache"])
api_v1_router.include_router(compliance.router, prefix="/compliance", tags=["Compliance & MTR Mill Certs"])
api_v1_router.include_router(sales.router, prefix="/sales", tags=["Sales Pipeline & Predictive Wear"])
api_v1_router.include_router(webhooks.router, prefix="/webhooks", tags=["Monday.com Webhooks"])
api_v1_router.include_router(ai.router, prefix="/ai", tags=["AI Tools"])
api_v1_router.include_router(assistant.router, prefix="/assistant", tags=["Assistant"])
api_v1_router.include_router(mail.router, prefix="/mail", tags=["Mail"])
api_v1_router.include_router(fedex.router, prefix="/fedex", tags=["FedEx"])
api_v1_router.include_router(carriers.router, prefix="/carriers", tags=["Carriers"])
api_v1_router.include_router(files.router, prefix="/files", tags=["Files"])
api_v1_router.include_router(search.router, prefix="/search", tags=["Search"])
api_v1_router.include_router(monday_push.router, prefix="/monday-push", tags=["monday push"])
api_v1_router.include_router(board_edit.router, prefix="/board-edit", tags=["board editing"])
api_v1_router.include_router(actions.router, prefix="/actions", tags=["actions"])
api_v1_router.include_router(create.router, prefix="/create", tags=["create"])
api_v1_router.include_router(records.router, prefix="/records", tags=["records"])
api_v1_router.include_router(book.router, prefix="/book", tags=["book"])
api_v1_router.include_router(accounts.router, prefix="/accounts", tags=["Company pages"])
api_v1_router.include_router(contacts.router, prefix="/contacts", tags=["contacts"])
api_v1_router.include_router(my_day.router, prefix="/my-day", tags=["my day"])
api_v1_router.include_router(my_day.brief_router, prefix="/brief", tags=["my day"])
api_v1_router.include_router(my_day.prep_router, prefix="/prep", tags=["my day"])
api_v1_router.include_router(my_day.since_router, prefix="/since", tags=["my day"])
api_v1_router.include_router(my_day.chase_router, prefix="/chase", tags=["my day"])
api_v1_router.include_router(calls.router, prefix="/calls", tags=["calls"])
api_v1_router.include_router(conversations.router, prefix="/conversations", tags=["conversations"])
api_v1_router.include_router(drawings.router, prefix="/drawings", tags=["Drawings"])
api_v1_router.include_router(jobs.router, prefix="/jobs", tags=["Jobs"])
api_v1_router.include_router(me.router, prefix="/me", tags=["Me"])
api_v1_router.include_router(database_check.router, prefix="/database", tags=["Health"])
api_v1_router.include_router(organize.aliases_router, prefix="/aliases", tags=["Organize"])
api_v1_router.include_router(organize.tags_router, prefix="/tags", tags=["Organize"])
api_v1_router.include_router(organize.vendor_contacts_router, prefix="/vendor-contacts", tags=["Organize"])
api_v1_router.include_router(organize.owners_router, prefix="/owners", tags=["Organize"])
api_v1_router.include_router(secretary.router, prefix="/secretary", tags=["Secretary"])
api_v1_router.include_router(follow.router, prefix="", tags=["Follow"])
api_v1_router.include_router(mail.settings_router, prefix="/me/mail-settings", tags=["Mail"])
api_v1_router.include_router(packets.router, prefix="/packets", tags=["Job packets"])
api_v1_router.include_router(jobs.catalog_router, prefix="/catalog", tags=["Catalog"])
api_v1_router.include_router(purchase_orders.router, prefix="/purchase-orders", tags=["Purchase orders"])
api_v1_router.include_router(ball.router, prefix="/ball", tags=["Ball"])
api_v1_router.include_router(workspace.router, prefix="/workspace", tags=["Workspace"])
api_v1_router.include_router(language.router, prefix="/language", tags=["Language"])
api_v1_router.include_router(exports.router, prefix="/exports", tags=["Downloads"])
api_v1_router.include_router(updates.router, prefix="/updates", tags=["Updates"])
api_v1_router.include_router(forms.router, prefix="/forms", tags=["Task forms"])
api_v1_router.include_router(packing_slips.router, prefix="/packing-slips", tags=["Packing Slips"])
api_v1_router.include_router(eng_notes.router, prefix="/engineering-notes", tags=["Engineering Notes"])
api_v1_router.include_router(coordination.projects_router, prefix="/projects", tags=["Projects & Milestones"])
api_v1_router.include_router(coordination.shipments_router, prefix="/shipments", tags=["Shipments"])
api_v1_router.include_router(coordination.alerts_router, prefix="/alerts", tags=["Staff Alerts"])
api_v1_router.include_router(coordination.vendors_router, prefix="/vendors", tags=["Vendor Lead Times"])
api_v1_router.include_router(coordination.rfqs_router, prefix="/rfqs", tags=["Customer RFQs"])
api_v1_router.include_router(coordination.autopilot_router, prefix="/autopilot", tags=["Autopilot"])
api_v1_router.include_router(coordination.boards_router, prefix="/boards", tags=["monday Boards"])

__all__ = ["api_v1_router"]
