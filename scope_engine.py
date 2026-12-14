"""
ScopeIQ — Business Analysis & Solution Planning engine (decision support; humans decide).

Takes a raw client brief (the messy email / doc / notes a BA actually receives)
and produces the full BA deliverable set, deterministically:

  1. Brief completeness score + missing-details register (what to ask BEFORE work starts)
  2. Problem / risk detection (vague language, compliance blind spots, schedule risk…)
  3. Business research scaffold (industry, customer segments, draft personas,
     competitor *categories* + research tasks, draft SWOT) — scaffolds and
     hypotheses only; the engine NEVER invents market facts or competitor data.
  4. End-to-end solution blueprint (layers, stack options with a recommendation)
  5. Feature list with MoSCoW priorities + full scope (in / out / assumptions)
  6. User flows (step chains + Mermaid diagram code)
  7. Cost & time estimation (transparent effort model, editable rate/team inputs)
  8. Proposal text + requirements handover pack

Everything is rule/evidence based: each finding quotes the brief text that
triggered it, so a human BA can defend or override every line.
"""
import io
import math
import re
import zipfile

import hashlib
import json

import pandas as pd

from numbers_integrity import (
    assess_completeness, build_elicitation_register, build_estimate,
    classify_risks, DEFAULT_OVERHEADS,
)
from traceability import (
    build_graph, validate_graph, build_adr_register, build_benefits_register,
    backlog_jira_csv, backlog_azure_csv, document_control, pack_index_md,
    PACK_TIERS,
)

# --------------------------------------------------------------------------
# 1. BRIEF COMPLETENESS — the elements a workable brief must contain
# --------------------------------------------------------------------------
BRIEF_ELEMENTS = [
    {"key": "goals", "label": "Business goals / objectives",
     "patterns": [r"\bgoal", r"\bobjective", r"\bwe want to (grow|increase|reduce|launch|sell)", r"\bpurpose\b"],
     "severity": "High", "question": "What business outcome should this project achieve, and how will you know it worked?"},
    {"key": "problem", "label": "Problem statement",
     "patterns": [r"\bproblem", r"\bcurrently\b.{0,90}\b(manual|difficult|slow|losing|struggl)", r"\bpain point", r"\bchallenge",
                  r"\blosing (track|customers|money|time|sales)", r"\bwe are (losing|struggling)", r"\bmistakes happen", r"\btakes too long"],
     "severity": "High", "question": "What is broken or missing today that this solution must fix?"},
    {"key": "users", "label": "Target users / customers",
     "patterns": [r"\busers?\b", r"\bcustomers?\b", r"\bpatients?\b", r"\bstudents?\b", r"\bvisitors?\b", r"\bclients?\b", r"\badmin"],
     "severity": "High", "question": "Exactly who will use this — which roles, roughly how many, and where are they located?"},
    {"key": "features", "label": "Feature / requirement list",
     "patterns": [r"\bfeature", r"\bshould (allow|let|have|support)", r"\bmust (allow|have|support)", r"\bbooking\b", r"\bpayment", r"\blogin", r"\bdashboard"],
     "severity": "High", "question": "Which features are essential for launch (v1) and which can wait for later phases?"},
    {"key": "platforms", "label": "Platforms (web / iOS / Android)",
     "patterns": [r"\bwebsite\b", r"\bweb app", r"\bios\b", r"\bandroid\b", r"\bmobile app", r"\bdesktop\b"],
     "severity": "Medium", "question": "Which platforms at launch — web only, or native/cross-platform mobile apps as well?"},
    {"key": "budget", "label": "Budget / budget range",
     "patterns": [r"\bbudget\b", r"\bBDT\b", r"\bUSD\b", r"\$\s?\d", r"\btaka\b", r"\bcost (of|around|up to)"],
     "severity": "High", "question": "What budget range is approved for v1? The estimate can then be fitted to it instead of discovered against it."},
    {"key": "timeline", "label": "Timeline / deadline",
     "patterns": [r"\bdeadline\b", r"\bby (january|february|march|april|may|june|july|august|september|october|november|december)",
                  r"\bwithin \d+ (week|month)", r"\bin \d+ (week|month)", r"\blaunch (date|in|by)"],
     "severity": "Medium", "question": "Is there a fixed launch date or event driving the timeline? What happens if it slips?"},
    {"key": "integrations", "label": "Integrations / third-party services",
     "patterns": [r"\bintegrat", r"\bapi\b", r"\bbkash\b", r"\bnagad\b", r"\bstripe\b", r"\bpaypal\b", r"\bsms\b", r"\bgoogle maps\b", r"\bpayment gateway"],
     "severity": "Medium", "question": "Which third-party services must be integrated, and who provides the accounts/API access?"},
    {"key": "content", "label": "Content / data readiness",
     "patterns": [r"\bcontent (is|will be) (ready|provided)", r"\bwe (have|will provide) (the )?(content|data|images|logo)", r"\bexisting (data|database|records)"],
     "severity": "Medium", "question": "Who supplies content, images and any existing data — and in what format and by when?"},
    {"key": "metrics", "label": "Success metrics / KPIs",
     "patterns": [r"\bkpi", r"\bmetric", r"\bsuccess (will be )?(measured|means)", r"\bconversion rate", r"\btarget of \d"],
     "severity": "Medium", "question": "Which numbers will you watch after launch to judge success (signups, bookings, revenue, retention)?"},
    {"key": "stakeholders", "label": "Stakeholders / decision maker",
     "patterns": [r"\bapprov", r"\bdecision", r"\bstakeholder", r"\bcontact person", r"\bmanager will", r"\bfounder"],
     "severity": "Low", "question": "Who approves designs, scope changes and final delivery? Name one decision maker to avoid approval loops."},
    {"key": "design", "label": "Design assets / Figma / brand",
     "patterns": [r"\bfigma\b", r"\blogo\b", r"\bbrand", r"\bdesign (is )?(ready|provided|in figma)", r"\bwireframe"],
     "severity": "Medium", "question": "Do you have a logo, brand guidelines or Figma designs, or should design start from scratch?"},
    {"key": "hosting", "label": "Hosting / infrastructure",
     "patterns": [r"\bhosting\b", r"\bserver\b", r"\bdomain\b", r"\baws\b", r"\bcloud\b", r"\bdeployed? (on|to)"],
     "severity": "Low", "question": "Where will it be hosted, and who owns the domain/hosting accounts?"},
    {"key": "maintenance", "label": "Maintenance / support expectations",
     "patterns": [r"\bmaintenance\b", r"\bsupport (after|plan|contract)", r"\bupdates? (after|post) launch", r"\bsla\b"],
     "severity": "Low", "question": "After launch, who maintains it — and what response time do you expect for issues?"},
    {"key": "competitors", "label": "Competitors / reference products",
     "patterns": [r"\bcompetitor", r"\bsimilar to\b", r"\blike (the )?\w+ (app|website|platform)", r"\breference (site|app|product)"],
     "severity": "Low", "question": "Which existing products should we study — what do you like or dislike about each?"},
]

# --------------------------------------------------------------------------
# 2. FEATURE CATALOGUE — keyword evidence -> feature, effort, default MoSCoW
#    days = development person-days for a competent mid-level team (v1 quality)
# --------------------------------------------------------------------------
FEATURE_CATALOG = [
    {"key": "auth", "name": "User registration & login", "category": "Accounts", "days": 5, "moscow": "Must",
     "keywords": [r"\blog ?in\b", r"\bsign ?up\b", r"\bregist", r"\baccounts?\b", r"\bauthenticat"]},
    {"key": "roles", "name": "Role-based access & permissions", "category": "Accounts", "days": 4, "moscow": "Should",
     "keywords": [r"\broles?\b", r"\bpermission", r"\badmin (panel|dashboard|can)", r"\baccess control"]},
    {"key": "profiles", "name": "User / provider profiles", "category": "Accounts", "days": 4, "moscow": "Should",
     "keywords": [r"\bprofiles?\b", r"\bcaregiver profiles", r"\bdoctor profiles", r"\bseller profiles"]},
    {"key": "catalog", "name": "Catalogue / listings (services or products)", "category": "Core", "days": 5, "moscow": "Must",
     "keywords": [r"\bcatalog", r"\blistings?\b", r"\bproducts? (list|page|catalog)", r"\bservices? (list|page|offered)"]},
    {"key": "search", "name": "Search & filtering", "category": "Core", "days": 4, "moscow": "Should",
     "keywords": [r"\bsearch\b", r"\bfilter"]},
    {"key": "booking", "name": "Booking / appointment scheduling", "category": "Core", "days": 7, "moscow": "Must",
     "keywords": [r"\bbook(ing)?\b", r"\bappointment", r"\bschedule (a|an|the)? ?(visit|session|appointment)", r"\breservation"]},
    {"key": "cart", "name": "Shopping cart", "category": "Commerce", "days": 4, "moscow": "Must",
     "keywords": [r"\bcart\b", r"\badd to cart"]},
    {"key": "checkout", "name": "Checkout & order management", "category": "Commerce", "days": 6, "moscow": "Must",
     "keywords": [r"\bcheckout\b", r"\borders?\b", r"\border management"]},
    {"key": "payments", "name": "Online payments (gateway integration)", "category": "Commerce", "days": 6, "moscow": "Must",
     "keywords": [r"\bpayment", r"\bbkash\b", r"\bnagad\b", r"\bstripe\b", r"\bpaypal\b", r"\bpay online", r"\bcard payment"]},
    {"key": "notifications", "name": "Notifications (SMS / email / push)", "category": "Engagement", "days": 4, "moscow": "Should",
     "keywords": [r"\bnotification", r"\bsms\b", r"\bemail alerts?", r"\bpush\b", r"\breminders?\b"]},
    {"key": "ratings", "name": "Ratings & reviews", "category": "Engagement", "days": 3, "moscow": "Should",
     "keywords": [r"\brating", r"\breviews?\b", r"\bfeedback (from|form)"]},
    {"key": "chat", "name": "In-app messaging / live chat", "category": "Engagement", "days": 8, "moscow": "Could",
     "keywords": [r"\bchat\b", r"\bmessaging\b", r"\blive chat", r"\bmessages? (between|to)"]},
    {"key": "maps", "name": "Maps & location features", "category": "Core", "days": 4, "moscow": "Could",
     "keywords": [r"\bmaps?\b", r"\blocation", r"\bnearby\b", r"\bgps\b", r"\btracking (of|the) (delivery|driver|caregiver)"]},
    {"key": "dashboard", "name": "Admin dashboard & management tools", "category": "Admin", "days": 6, "moscow": "Must",
     "keywords": [r"\badmin (dashboard|panel)", r"\bdashboard (for|to) (manage|admin|monitor)", r"\bmanagement (panel|dashboard|tools)"]},
    {"key": "reports", "name": "Reports & analytics", "category": "Admin", "days": 5, "moscow": "Should",
     "keywords": [r"\breports?\b", r"\banalytics\b", r"\bstatistics\b", r"\binsights? (into|on)"]},
    {"key": "cms", "name": "Content management (CMS pages)", "category": "Admin", "days": 4, "moscow": "Could",
     "keywords": [r"\bcms\b", r"\bcontent management", r"\bblog\b", r"\bedit (pages|content)"]},
    {"key": "multilingual", "name": "Multi-language support", "category": "Platform", "days": 5, "moscow": "Could",
     "keywords": [r"\bbangla\b", r"\bbengali\b", r"\bmulti-?language", r"\btwo languages", r"\benglish and"]},
    {"key": "mobile", "name": "Mobile apps (iOS + Android)", "category": "Platform", "days": 18, "moscow": "Should",
     "keywords": [r"\bios\b", r"\bandroid\b", r"\bmobile app", r"\bapp (for|on) (iphone|android|mobile)"]},
    {"key": "api", "name": "Public API / third-party API integrations", "category": "Platform", "days": 6, "moscow": "Could",
     "keywords": [r"\bapi integration", r"\bintegrate with\b", r"\bthird-party api", r"\bconnect (to|with) (our|the) (system|crm|erp)"]},
    {"key": "ai", "name": "AI / recommendation features", "category": "Advanced", "days": 10, "moscow": "Could",
     "keywords": [r"\bai\b", r"\bmachine learning", r"\brecommendation (engine|system)", r"\bchatbot", r"\bsmart (matching|search|suggestions)"]},
]

# Per-feature delivery detail: user stories, acceptance criteria and
# dependencies — the depth a delivery team (and a client sign-off) needs.
FEATURE_DETAILS = {
    "auth": {"stories": ["As a new user, I can register with email/phone and a password so that I can access my account.", "As a returning user, I can log in and reset a forgotten password so that I am never locked out."],
             "acceptance": ["Registration rejects duplicate emails/phones with a clear message", "Passwords are stored hashed; 5 failed logins trigger a temporary lock", "Password reset link expires within 1 hour"],
             "depends": []},
    "roles": {"stories": ["As an admin, I can assign roles to staff so that each person only sees what their job needs.", "As a staff member, I only see menus and actions my role allows."],
              "acceptance": ["At least admin + one operational role are configurable without code changes", "Direct URL access to a forbidden page returns an access-denied response", "Role changes are written to the audit log"],
              "depends": ["User registration & login"]},
    "profiles": {"stories": ["As a user, I can view and edit my profile so that my details stay correct.", "As a customer, I can view a provider's profile (photo, credentials, ratings) before booking."],
                 "acceptance": ["Profile photo upload validates type and size", "Public profiles show only fields marked public", "Users can deactivate their own account"],
                 "depends": ["User registration & login"]},
    "catalog": {"stories": ["As a visitor, I can browse the catalogue/listings so that I can discover what is offered.", "As an admin, I can add, edit and deactivate listings without a developer."],
                "acceptance": ["Listings paginate or lazy-load beyond 24 items", "Deactivated listings disappear from public view immediately", "Each listing shows price/availability state accurately"],
                "depends": ["Admin dashboard & management tools"]},
    "search": {"stories": ["As a user, I can search and filter listings so that I find a matching option in under a minute.", "As a user, I get a helpful empty-results state with suggestions instead of a dead end."],
               "acceptance": ["Filters combine (e.g. area + price) and can be cleared in one click", "Search returns results within 1 second on catalogue-sized data", "Zero-result searches are logged for the admin"],
               "depends": ["Catalogue / listings (services or products)"]},
    "booking": {"stories": ["As a customer, I can book a service/slot and receive confirmation so that I know my booking is secured.", "As an admin, I can view, reschedule and cancel bookings from one calendar/list."],
                "acceptance": ["Double-booking the same slot is impossible (conflict check at save time)", "Customer and provider both receive a confirmation notification", "Cancellation follows the stated cancellation policy windows"],
                "depends": ["User registration & login", "Notifications (SMS / email / push)"]},
    "cart": {"stories": ["As a shopper, I can add items to a cart and change quantities before paying.", "As a shopper, my cart survives if I leave and return later."],
             "acceptance": ["Cart totals recalculate instantly on quantity change", "Out-of-stock items are flagged before checkout", "Cart persists for logged-in users across sessions"],
             "depends": ["Catalogue / listings (services or products)"]},
    "checkout": {"stories": ["As a shopper, I can check out with my delivery details and see a final total before paying.", "As an admin, I can see and manage every order's status from placement to delivery."],
                 "acceptance": ["Order is created exactly once per checkout (no duplicates on refresh/retry)", "Customer receives an order confirmation with order ID", "Admin can update order status and the customer sees it"],
                 "depends": ["Shopping cart"]},
    "payments": {"stories": ["As a customer, I can pay online through the gateway and get a receipt.", "As an admin, I can reconcile payments against orders and process refunds."],
                 "acceptance": ["Card/bank details never touch the platform's own servers (gateway-hosted)", "Failed payments leave the order unpaid with a retry path — never half-paid", "Every payment has a gateway transaction ID stored for reconciliation"],
                 "depends": ["Checkout & order management"]},
    "notifications": {"stories": ["As a user, I receive SMS/email/push updates at each important step so that I never have to chase status.", "As an admin, I can see which notifications were delivered or failed."],
                      "acceptance": ["Notifications trigger within 1 minute of the status change", "Failed sends are logged with the provider's error", "Users can opt out of marketing notifications (transactional ones continue)"],
                      "depends": ["User registration & login"]},
    "ratings": {"stories": ["As a customer, I can rate and review a completed service/order so that others can choose well.", "As an admin, I can moderate reviews before they appear publicly."],
                "acceptance": ["Only customers with a completed order/booking can review it", "Average rating recalculates immediately on approval", "Abusive reviews can be hidden with a recorded reason"],
                "depends": ["User / provider profiles"]},
    "chat": {"stories": ["As a customer, I can message the provider/support inside the platform instead of using personal channels.", "As support staff, I can see conversation history per customer."],
             "acceptance": ["Messages deliver in near-real-time with read states", "Chat history is retained and searchable by admin", "File/image sharing follows the platform's size/type limits"],
             "depends": ["User registration & login", "Notifications (SMS / email / push)"]},
    "maps": {"stories": ["As a user, I can see locations/coverage on a map so that I can judge distance before booking.", "As an operations user, I can track an active delivery/service location."],
             "acceptance": ["Map loads with graceful fallback if the maps API is unavailable", "Location data shown only with the relevant party's consent", "Address search autocompletes local addresses"],
             "depends": []},
    "dashboard": {"stories": ["As an admin, I can manage users, content and operations from one dashboard.", "As an admin, I see today's key numbers (orders/bookings, revenue, exceptions) at a glance."],
                  "acceptance": ["Dashboard loads in under 3 seconds with production-sized data", "Destructive actions ask for confirmation and are audit-logged", "Dashboard respects role permissions"],
                  "depends": ["Role-based access & permissions"]},
    "reports": {"stories": ["As a manager, I can generate period reports (sales, bookings, users) and export them to CSV/Excel.", "As a manager, I can compare this period with the previous one."],
                "acceptance": ["Report totals reconcile exactly with the underlying records", "Exports open correctly in Excel with proper headers", "Reports respect the viewer's role permissions"],
                "depends": ["Admin dashboard & management tools"]},
    "cms": {"stories": ["As a content editor, I can update pages, banners and FAQs without a developer.", "As a visitor, I always see current, correctly formatted content."],
            "acceptance": ["Draft vs published states exist; drafts are never public", "Every publish keeps a restorable previous version", "Editors cannot publish outside their assigned sections (if roles apply)"],
            "depends": ["Admin dashboard & management tools"]},
    "multilingual": {"stories": ["As a user, I can switch the interface language and see fully translated content.", "As an admin, I can manage translations per language from one place."],
                     "acceptance": ["No untranslated keys visible in the UI (fallback language shown instead)", "Dates, numbers and currency format per selected language", "Language choice persists across sessions"],
                     "depends": []},
    "mobile": {"stories": ["As a mobile user, I can do everything core on the app that I can do on the web.", "As an app user, I receive push notifications for important updates."],
               "acceptance": ["App passes store review requirements (privacy policy, account deletion path)", "Core flows work on a mid-range Android device over 4G", "App and web show identical prices/availability (single backend)"],
               "depends": ["User registration & login", "Notifications (SMS / email / push)"]},
    "api": {"stories": ["As an operations user, data syncs with our existing system automatically instead of by re-typing.", "As a developer, I can read the integration's API documentation and test in a sandbox."],
            "acceptance": ["Sync failures retry automatically and alert after repeated failure", "API keys/secrets are stored encrypted and never shown in plain text after creation", "Integration has a sandbox/test mode before go-live"],
            "depends": []},
    "ai": {"stories": ["As a user, I get smart suggestions/matching that save me time.", "As an admin, I can see and override AI decisions that affect customers."],
           "acceptance": ["AI output quality is measured on a labelled test set before launch", "Every AI decision affecting a customer is logged with its inputs", "A non-AI fallback exists when the AI service is unavailable"],
           "depends": []},
}

FEATURE_ENTITIES = {
    "auth": ["User"], "roles": ["Role", "Permission", "AuditLog"], "profiles": ["UserProfile"],
    "catalog": ["CatalogueItem", "Category"], "search": ["SearchLog"], "booking": ["Booking", "TimeSlot"],
    "cart": ["Cart", "CartItem"], "checkout": ["Order", "OrderItem"], "payments": ["Payment", "Refund", "Invoice"],
    "notifications": ["Notification"], "ratings": ["Review"], "chat": ["Conversation", "Message"],
    "maps": ["Location"], "dashboard": [], "reports": [], "cms": ["ContentPage", "MediaAsset"],
    "multilingual": ["Translation"], "mobile": ["DeviceToken"], "api": ["IntegrationSync"], "ai": ["AICallLog"],
}

# What an experienced BA adds for each industry: candidate features clients
# routinely forget, the compliance/quality checklist, and typical integrations.
INDUSTRY_PACKS = {
    "Healthcare": {
        "features": [("Patient consent & data-privacy management", 5, "Health data is sensitive; consent capture and access rules are legal protection, not polish."),
                     ("Audit trail for record access", 4, "Every view/edit of a patient record should be traceable."),
                     ("Telemedicine / video consultation", 9, "Often requested in phase 2 — surfacing it now prevents a rebuild."),
                     ("Insurance / claim document upload", 4, "Patients and providers exchange documents in almost every care workflow.")],
        "compliance": ["Personal health data encrypted in transit and at rest", "Consent captured before collecting health information", "Role-based access: staff see only their patients", "Data retention and deletion policy agreed in writing", "Backup and recovery tested before go-live"],
        "integrations": ["SMS gateway for appointment reminders", "Payment gateway (if fees are collected)", "Hospital/clinic information system (if any)", "Video SDK (if telemedicine is in scope)"]},
    "E-commerce / retail": {
        "features": [("Inventory & stock management", 6, "Overselling out-of-stock items is the #1 early trust killer."),
                     ("Discount coupons & promotions", 4, "Campaigns drive sales; retrofitting pricing logic is painful."),
                     ("Abandoned-cart recovery messages", 3, "Cheap feature, measurable revenue recovery."),
                     ("Delivery partner / courier integration", 5, "Manual waybill entry does not scale past ~30 orders a day.")],
        "compliance": ["Consumer pricing shows all charges before payment (no surprise fees)", "Refund/return policy published and enforced in the order flow", "Payment data handled only by the gateway (PCI scope kept minimal)", "Customer data export/deletion process defined"],
        "integrations": ["Payment gateway (cards + mobile money)", "Courier/delivery API", "SMS gateway for order updates", "Analytics (GA4 or equivalent)"]},
    "Education": {
        "features": [("Quiz / assessment engine", 7, "Learning platforms live or die on practice and feedback."),
                     ("Certificates on completion", 3, "A strong enrolment motivator and shareable proof."),
                     ("Parent / guardian progress view", 4, "For school-age learners, the payer is usually the parent."),
                     ("Offline / low-bandwidth lesson access", 6, "Students on weak connections are the norm, not the edge case.")],
        "compliance": ["Student data (often minors) handled with guardian consent where required", "Content licensing confirmed for all uploaded material", "Accessibility basics: captions/transcripts for video lessons", "Clear refund policy for course purchases"],
        "integrations": ["Payment gateway for fees", "Video hosting (YouTube unlisted / Vimeo / S3+CDN)", "SMS gateway for class reminders", "Email service for certificates"]},
    "Finance / fintech": {
        "features": [("KYC identity verification", 8, "Regulated money movement requires verified identities — plan it from day one."),
                     ("Two-factor authentication (2FA)", 3, "Table stakes for any account holding money."),
                     ("Transaction ledger & statements", 6, "An auditable double-entry style ledger prevents balance disputes."),
                     ("Fraud / anomaly alerts", 5, "Unusual transactions flagged before they become losses.")],
        "compliance": ["Regulatory licence/permission position confirmed before build", "KYC/AML checks designed with the compliance owner", "PCI-DSS scope minimised via gateway-hosted payments", "Full audit trail for every money movement", "Penetration test before launch"],
        "integrations": ["Payment/banking rails or aggregator", "SMS gateway for OTP", "Identity verification provider", "Credit/sanction screening (if applicable)"]},
    "Logistics / delivery": {
        "features": [("Rider/driver app or mobile view", 8, "Field staff cannot work from a desktop dashboard."),
                     ("Proof of delivery (photo/signature/OTP)", 4, "Ends most delivery disputes before they start."),
                     ("COD reconciliation", 5, "Cash-on-delivery leakage is the silent profit killer."),
                     ("Merchant billing & statements", 4, "Merchants churn when payouts are opaque.")],
        "compliance": ["Customer phone/address data shared with riders only for active jobs", "Location tracking consent from riders, with off-duty stop", "Delivery data retention period defined"],
        "integrations": ["Maps & routing API", "SMS gateway for tracking updates", "Payment gateway for merchant payouts", "Merchant's existing system (API) if any"]},
    "Real estate": {
        "features": [("Lead management (CRM-lite)", 6, "Listings generate enquiries; losing enquiries loses the sale."),
                     ("Mortgage / EMI calculator", 2, "High-engagement tool buyers expect on property pages."),
                     ("Saved searches & alerts", 4, "Brings buyers back when matching properties appear."),
                     ("Agent performance reports", 3, "Agencies need to know which agents convert.")],
        "compliance": ["Listing accuracy responsibility assigned (who verifies each listing)", "Customer enquiry data used only for the enquiry purpose", "Fair-display of fees/charges in listings"],
        "integrations": ["Maps API for property locations", "WhatsApp click-to-chat", "Email/SMS for enquiry alerts", "Analytics for listing performance"]},
    "Food / restaurant": {
        "features": [("Live order tracking for customers", 4, "Reduces 'where is my food?' calls dramatically."),
                     ("Kitchen / branch order display", 5, "Printed tickets get lost; a kitchen view does not."),
                     ("Loyalty / repeat-order programme", 4, "Repeat customers are the profit in food delivery."),
                     ("Delivery zone & fee management", 3, "Zones change often; hard-coding them means developer calls.")],
        "compliance": ["Food prices and charges shown inclusive before checkout", "Allergen/ingredient information policy for menu items", "Refund policy for failed/wrong deliveries published"],
        "integrations": ["Payment gateway", "SMS gateway for order status", "Maps for delivery zones", "POS system (if the restaurant uses one)"]},
    "Travel / hospitality": {
        "features": [("Seasonal / dynamic pricing rules", 5, "Rates change by season and demand; manual edits do not scale."),
                     ("Channel manager / OTA sync", 7, "Double bookings across channels destroy reputation."),
                     ("Guest messaging (pre-arrival, review requests)", 3, "Drives reviews, which drive future bookings."),
                     ("Promo codes for direct bookings", 3, "The tool that pulls guests away from commission-charging OTAs.")],
        "compliance": ["Cancellation/refund policy enforced identically across channels", "Guest ID/payment data handled per gateway and local rules", "Tax/VAT treatment of rates confirmed with the accountant"],
        "integrations": ["Payment gateway", "Channel manager API", "Google Maps", "Email/SMS for confirmations and reminders"]},
    "General / SaaS": {
        "features": [("Subscription billing & plans", 7, "If it is SaaS, plan/upgrade/dunning logic is core, not an add-on."),
                     ("Onboarding checklist / guided setup", 4, "Activation in the first session decides retention."),
                     ("Usage analytics for the product team", 4, "You cannot improve what the product does not measure."),
                     ("Data export (customer's own data)", 3, "Customers and regulators increasingly require it.")],
        "compliance": ["Privacy policy + terms drafted before launch", "Tenant data isolation verified by test (for multi-tenant)", "Backup, uptime and support SLA defined in the plan", "Account deletion path exists (stores require it for apps)"],
        "integrations": ["Payment/subscription provider", "Email service (transactional)", "Analytics (product + web)", "Error monitoring (e.g. Sentry)"]},
}


def build_nfrs(detected_keys: set, industry: str, text: str) -> list:
    """Non-functional requirements a BA should pin down for this scope —
    generated from the detected features and industry, each with its reason."""
    nfrs = [
        {"area": "Performance", "requirement": "Key pages/actions respond within 2 seconds at expected peak load", "why": "Slow platforms lose users; 'fast' in a brief is not measurable until it is a number."},
        {"area": "Security", "requirement": "HTTPS everywhere, hashed passwords, role-checked access on every restricted page", "why": "Baseline for any system holding user accounts."},
        {"area": "Availability & backup", "requirement": "Automated daily backups with a tested restore, target uptime agreed (e.g. 99.5%)", "why": "Backups that were never restored are a hope, not a plan."},
        {"area": "Usability", "requirement": "Core flows completable on a mid-range Android phone over 4G", "why": "That is the real device/network most customers use."},
    ]
    if "payments" in detected_keys:
        nfrs.append({"area": "Payments integrity", "requirement": "Payment state machine with idempotent callbacks; daily reconciliation report", "why": "Duplicate or lost payment callbacks are the most expensive class of bug in commerce."})
    if industry == "Healthcare" or _has([r"\bpatient", r"\bmedical record", r"\bhealth data"], text):
        nfrs.append({"area": "Privacy (health data)", "requirement": "Health/personal data encrypted at rest, access audit-logged, consent recorded", "why": "Health data carries legal and reputational risk far beyond ordinary user data."})
    if industry == "Finance / fintech":
        nfrs.append({"area": "Auditability", "requirement": "Immutable audit trail for every balance-affecting action", "why": "Money systems must be able to prove what happened, not just state it."})
    if "mobile" in detected_keys:
        nfrs.append({"area": "Mobile quality", "requirement": "App size and offline behaviour agreed; crash reporting enabled from day one", "why": "Store ratings are decided by the worst devices, not the test phone."})
    if "multilingual" in detected_keys:
        nfrs.append({"area": "Localisation quality", "requirement": "All UI strings externalised; translation reviewed by a native speaker before launch", "why": "Machine-translated UI quietly destroys trust in the second language."})
    if "ai" in detected_keys or "chat" in detected_keys:
        nfrs.append({"area": "AI / automation safety", "requirement": "AI-assisted decisions are logged and human-overridable; a non-AI fallback path exists", "why": "Automation without an override becomes an incident, not a feature."})
    nfrs.append({"area": "Analytics", "requirement": "The agreed success metrics are instrumented from launch day (events + dashboard)", "why": "Retrofitting measurement after launch loses the baseline the KPIs need."})
    return nfrs


ROLE_PATTERNS = {
    "Customer / service user": [r"\bcustomers?\b", r"\bpatients?\b", r"\bclients?\b", r"\bfamilies\b", r"\busers? (can|will|should)"],
    "Service provider / seller": [r"\bcaregivers?\b", r"\bdoctors?\b", r"\bnurses?\b", r"\bsellers?\b", r"\bvendors?\b", r"\bproviders?\b", r"\bteachers?\b", r"\bdrivers?\b"],
    "Administrator / operations": [r"\badmin", r"\boperations team", r"\bstaff\b", r"\bmanagers?\b"],
    "Guest visitor": [r"\bvisitors?\b", r"\bguests?\b", r"\bbrowse without"],
}

INDUSTRY_PATTERNS = {
    "Healthcare": [r"\bpatient", r"\bnurs", r"\bdoctor", r"\bclinic", r"\bhospital", r"\bhealth", r"\bcaregiver", r"\bmedical"],
    "E-commerce / retail": [r"\bshop\b", r"\bstore\b", r"\bproducts?\b", r"\bcart\b", r"\bcheckout", r"\bdelivery of (products|goods|orders)"],
    "Education": [r"\bstudent", r"\bcourse", r"\bteacher", r"\bschool", r"\buniversity", r"\blessons?\b", r"\btuition"],
    "Finance / fintech": [r"\bloan", r"\bbanking", r"\bfintech", r"\binvestment", r"\binsurance", r"\bwallet"],
    "Logistics / delivery": [r"\blogistics", r"\bcourier", r"\bparcel", r"\bfleet", r"\bwarehouse"],
    "Real estate": [r"\bproperty", r"\bproperties", r"\breal estate", r"\brent(al)? (house|apartment|flat)", r"\blandlord"],
    "Food / restaurant": [r"\brestaurant", r"\bfood (delivery|order)", r"\bmenu\b", r"\bchef"],
    "Travel / hospitality": [r"\bhotel", r"\btravel", r"\btour", r"\bflight", r"\bholiday"],
    "General / SaaS": [r"\bsaas\b", r"\bsubscription\b", r"\bchurn\b", r"\bsoftware (for|to) (small|businesses|companies|factories)", r"\bper (user|month|seat)", r"\bmulti-tenant"],
}

COMPETITOR_CATEGORIES = {
    "Healthcare": ["Local clinic/hospital portals with booking", "Regional home-care and telehealth apps", "International telehealth platforms active in the market", "Informal channels customers use today (phone, Facebook pages, referrals)"],
    "E-commerce / retail": ["Marketplaces already selling the same categories", "Direct competitors' own web stores", "Social commerce (Facebook/Instagram shops) in the same niche", "General e-commerce platforms with wider logistics"],
    "Education": ["Established LMS platforms (local and global)", "YouTube/social-media-based teaching channels", "Direct rival institutes with online offerings"],
    "Finance / fintech": ["Banks' own apps", "Mobile financial services (wallets)", "Regional fintech startups in the same segment"],
    "Logistics / delivery": ["National courier networks with booking portals", "Ride/delivery super-apps", "Informal agent-based booking"],
    "Real estate": ["Property listing portals", "Agency websites with search", "Facebook groups/marketplace listings"],
    "Food / restaurant": ["Food-delivery super-apps", "Restaurants' own ordering pages", "Phone/WhatsApp ordering (the real incumbent)"],
    "Travel / hospitality": ["Global OTAs (booking platforms)", "Local travel agencies with online booking", "Airline/hotel direct sites"],
    "General / SaaS": ["Direct software competitors in the niche", "General-purpose tools customers currently substitute (spreadsheets, messaging apps)", "International SaaS products with localisation gaps"],
}

VAGUE_WORDS = ["user-friendly", "user friendly", "fast", "modern", "etc.", "etc", "various", "some features",
               "and so on", "best quality", "world-class", "seamless", "cutting-edge", "simple and easy",
               "reasonable cost", "as soon as possible", "asap", "everything", "all features", "like uber",
               "like facebook", "like daraz", "like pathao"]


def _find(patterns, text):
    """Return the first matched snippet (evidence) for any pattern, else None."""
    for p in patterns:
        m = re.search(p, text, flags=re.IGNORECASE)
        if m:
            start = max(0, m.start() - 40)
            end = min(len(text), m.end() + 60)
            return re.sub(r"\s+", " ", text[start:end]).strip()
    return None


def _has(patterns, text):
    return any(re.search(p, text, flags=re.IGNORECASE) for p in patterns)


# --------------------------------------------------------------------------
# 3. CORE ANALYSIS
# --------------------------------------------------------------------------
def analyse_brief(text: str, meta: dict) -> dict:
    """Run the full BA pipeline on a raw brief. meta keys (all optional):
    client_name, industry ('Auto' or an override), currency, day_rate,
    team_size, stated_weeks (client's hoped timeline, if known)."""
    text = text or ""
    low = text.lower()
    meta = dict(meta or {})

    # ---- completeness: absent / vague / specified + estimability verdict ----
    completeness_detail = assess_completeness(BRIEF_ELEMENTS, text)
    elicitation = build_elicitation_register(completeness_detail)
    # External-system integration (HIS/EHR/ERP/CRM...) is a discovery blocker
    # even when "integrations" as an element is specified: sandbox access,
    # API documentation and data formats are outside the build team's control.
    _ext_system = _find([r"\b(his|ehr|emr)\b", r"hospital information system",
                         r"electronic (health|medical) record",
                         r"integrate with (our|the) existing",
                         r"connect (to|with) (our|the) (system|crm|erp)"], text)
    if _ext_system and not _has([r"\bsandbox\b", r"api documentation", r"test environment",
                                 r"data format", r"hl7", r"\bfhir\b"], text):
        elicitation.insert(0, {
            "id": "GAP-INT-001", "element_key": "integrations",
            "element": "External-system integration access", "status": "vague",
            "critical": True,
            "question": "For the existing-system integration: who owns that system, is there "
                        "API documentation and a sandbox/test environment, what data format "
                        "and identifiers are used, and who approves access?",
            "why_it_matters": "Integration effort is dominated by access, documentation quality "
                              "and test data — none of which the brief evidences.",
            "owner_role": "Client operations lead / system owner",
            "default_assumption": "Assume no sandbox or documentation until proven; integration "
                                  "estimate carries high uncertainty and excludes vendor-side changes.",
            "priority_score": 12, "priority": "High",
            "answer_status": "Open — unanswered", "provenance": "inferred",
            "evidence": _ext_system,
        })
    found = [{"element": r["element"], "evidence": r["evidence"], "status": r["status"]}
             for r in completeness_detail["elements"] if r["status"] != "absent"]
    missing = [{"element": r["element"], "severity": r["severity"],
                "question_to_ask": r["question"], "status": r["status"],
                "critical": r["critical"]}
               for r in completeness_detail["elements"] if r["status"] == "absent"]
    # Internal coverage ratio only (compat); never displayed as a bare %.
    completeness = round(completeness_detail["detected"] / len(BRIEF_ELEMENTS) * 100, 1)

    # ---- industry ----
    industry = meta.get("industry") or "Auto"
    if industry == "Auto":
        best, best_hits = "General / SaaS", 0
        for ind, pats in INDUSTRY_PATTERNS.items():
            hits = sum(1 for p in pats if re.search(p, low))
            if hits > best_hits:
                best, best_hits = ind, hits
        industry = best if best_hits else "General / SaaS"

    # ---- roles ----
    roles = [role for role, pats in ROLE_PATTERNS.items() if _has(pats, text)]
    if not roles:
        roles = ["Customer / service user"]

    # ---- features ----
    feat_rows, detected_keys = [], set()
    for f in FEATURE_CATALOG:
        ev = _find(f["keywords"], text)
        if ev:
            detected_keys.add(f["key"])
            moscow = f["moscow"]
            if re.search(r"\bmust\b[^.]{0,60}" + f["keywords"][0], text, flags=re.IGNORECASE):
                moscow = "Must"
            det = FEATURE_DETAILS.get(f["key"], {})
            feat_rows.append({"key": f["key"], "feature": f["name"], "category": f["category"], "moscow": moscow,
                              "provenance": "stated", "moscow_provenance": "assumed",
                              "dev_days": f["days"], "evidence": ev,
                              "user_stories": " | ".join(det.get("stories", [])),
                              "acceptance_criteria": " | ".join(det.get("acceptance", [])),
                              "depends_on": ", ".join(det.get("depends", []))})
    features = pd.DataFrame(feat_rows).sort_values(
        by=["moscow", "category"], key=lambda s: s.map({"Must": 0, "Should": 1, "Could": 2, "Won't": 3}) if s.name == "moscow" else s
    ).reset_index(drop=True) if feat_rows else pd.DataFrame(
        columns=["key", "feature", "category", "moscow", "provenance", "moscow_provenance",
                 "dev_days", "evidence", "user_stories", "acceptance_criteria", "depends_on"])

    # unclassified requirement mentions: bullet / numbered lines not explained by the catalogue
    mentions = []
    for line in text.splitlines():
        ls = line.strip()
        if re.match(r"^([-*•]|\d+[.)])\s+", ls) and len(ls) > 12:
            mentions.append(re.sub(r"^([-*•]|\d+[.)])\s+", "", ls))
    unclassified = [m for m in mentions if not any(
        re.search(p, m, flags=re.IGNORECASE) for f in FEATURE_CATALOG for p in f["keywords"])][:12]

    # ---- vague language ----
    vague_hits, _seen_spans = [], set()
    for w in VAGUE_WORDS:
        for m in re.finditer(re.escape(w), low):
            if m.start() in _seen_spans:
                continue  # e.g. 'etc.' and 'etc' matching the same occurrence
            _seen_spans.add(m.start())
            start = max(0, m.start() - 35)
            vague_hits.append({"phrase": w, "context": re.sub(r"\s+", " ", text[start:m.end() + 45]).strip()})
            break

    # ---- risks & problems (before work starts) ----
    risks = []
    def risk(title, evidence, impact, mitigation, severity="Medium"):
        risks.append({"risk": title, "evidence": evidence, "impact": impact,
                      "mitigation": mitigation, "severity": severity,
                      "provenance": "inferred"})
    if vague_hits:
        risk("Ambiguous language in the brief", f"{len(vague_hits)} vague phrase(s), e.g. '{vague_hits[0]['phrase']}'",
             "Developers interpret it their way; the client expects something else — rework and disputes follow.",
             "Replace each vague phrase with a measurable criterion during discovery (e.g. 'fast' -> 'pages load < 2s on 4G').", "Medium")
    if "payments" in detected_keys and not _has([r"\bpci\b", r"\bsecurity (policy|audit|measures|requirements|standards)", r"\brefund polic", r"\bssl\b", r"\bencrypt", r"\bkyc\b", r"\b2fa\b", r"\btwo-factor"], text):
        risk("Payments without a security/refund position", "Payment features requested; no mention of gateway security, refunds or reconciliation.",
             "Chargebacks, failed-payment disputes and manual reconciliation work after launch.",
             "Confirm gateway (e.g. SSLCommerz / bKash / Stripe by market), refund policy and who reconciles settlements — before build.", "High")
    if industry == "Healthcare" and _has([r"\bpatient", r"\bmedical record", r"\bhealth data",
                                          r"\bcaregiver", r"\bnurse", r"\bclinic", r"\bhospital"], text) and not _has([r"\bprivacy\b", r"\bconsent\b", r"\bconfidential", r"\bdata protection", r"\bhipaa"], text):
        risk("Health data with no privacy/consent position", "Healthcare brief handling personal health details; privacy, consent and access control are not mentioned.",
             "Trust and legal exposure; rework of data model and permissions if raised late.",
             "Add a data-protection section to requirements: what is collected, who can see it, consent and retention rules.", "High")
    if _has([r"\bpersonal data", r"\buser data", r"\bcustomer data"], text) and not _has([r"\bprivacy\b", r"\bconsent\b", r"\bdata protection", r"\bgdpr"], text):
        risk("Personal data collected, protection unspecified", "The brief collects personal data but says nothing about privacy or consent.",
             "Compliance and trust risk; possible redesign of registration and data handling.",
             "Define data minimisation, consent wording and deletion policy in discovery.", "Medium")
    if "mobile" in detected_keys and not _has([r"\bflutter\b", r"\breact native\b", r"\bcross-platform", r"\bnative\b"], text):
        risk("Two mobile platforms, no build approach decided", "iOS + Android requested without stating native vs cross-platform.",
             "Native builds roughly double app effort; an undecided approach invalidates early estimates.",
             "Decide in discovery: cross-platform (Flutter/React Native) for v1 unless a platform-specific feature forces native.", "Medium")
    if "chat" in detected_keys or "ai" in detected_keys:
        risk("Advanced feature in v1 scope", "Chat and/or AI features detected in the initial scope.",
             "These are the most commonly underestimated items; they pull timeline and testing effort.",
             "Phase them: launch core flows first, move chat/AI to phase 2 unless they ARE the product.", "Medium")
    if _ext_system:
        risk("External-system integration without access evidence",
             f"Brief requires integration with an existing system ('{_ext_system}'); "
             "no sandbox, API documentation, data format or system owner is stated.",
             "Integration is the classic schedule sink: access approvals, undocumented APIs "
             "and no test environment can stall the whole build.",
             "Discovery must secure: system owner, API documentation, sandbox/test access, "
             "data format/identifiers and error/retry expectations — before committing dates.",
             "High")
    _word_count = len(text.split())
    if _word_count < 20 or (completeness_detail["detected"] <= 1 and not detected_keys):
        risk("Brief contains no usable requirements",
             f"Only {_word_count} word(s) supplied; {completeness_detail['coverage_label']}.",
             "There is nothing to scope or estimate from; any feature list or figure "
             "produced now would be invented, not analysed.",
             "Run discovery first: problem, users, must-have features, budget range and "
             "timeline. Treat this output as a question list, not an estimate.", "High")
    if completeness_detail["detected"] >= 3 and not _has(BRIEF_ELEMENTS[9]["patterns"], text):
        risk("No success metrics defined", "Brief states no KPI or success measure.",
             "No way to prove the project worked; scope debates replace measurement after launch.",
             "Agree 2–3 launch KPIs in the proposal (bookings, signups, conversion) and instrument analytics from day one.", "Medium")
    stated_weeks = meta.get("stated_weeks")
    # (schedule-risk check runs after estimation, below)

    # ---- research scaffold ----
    segments = []
    seg_hints = {
        "Healthcare": ["Patients / families booking care", "Caregivers & nurses supplying services", "Clinic/hospital partners referring patients"],
        "E-commerce / retail": ["Online shoppers in the target category", "Repeat buyers / loyal customers", "Sellers or suppliers (if marketplace)"],
        "Education": ["Students (primary buyers/learners)", "Parents (payers, for school-age segments)", "Teachers / instructors supplying content"],
        "Finance / fintech": ["Retail users managing money", "SMEs needing the service", "Agents/partners distributing it"],
    }.get(industry, ["Primary end users of the product", "Paying customers (if different from users)", "Internal operations users"])
    for s in seg_hints:
        segments.append({"segment": s, "status": "Hypothesis from brief/industry — validate with 5–8 customer interviews",
                         "key_questions": "What do they use today? What frustrates them? What would make them switch/pay?"})
    personas = []
    persona_traits = {
        "Customer / service user": ("Busy, mobile-first, compares 2–3 options before committing",
                                    "Complete the core task (book / buy / apply) in under 3 minutes", "Confusing flows, hidden prices, slow response"),
        "Service provider / seller": ("Works from a phone, often between jobs",
                                      "Get steady work/orders with clear schedules and payouts", "Unclear earnings, late payments, no-shows"),
        "Administrator / operations": ("Juggles phone calls, spreadsheets and the dashboard",
                                       "See everything in one place and resolve exceptions fast", "Duplicate data entry, no audit trail"),
        "Guest visitor": ("Arrives from search or social media, undecided",
                          "Understand the offer and trust it within seconds", "Walls of text, forced signup before seeing value"),
    }
    for r in roles[:3]:
        trait, goal, pain = persona_traits.get(r, ("", "", ""))
        personas.append({"persona": f"Draft persona — {r}", "profile": trait, "main_goal": goal, "pain_points": pain,
                         "note": "Draft generated from the brief's roles. Validate and name real personas during discovery interviews."})
    swot = {
        "Strengths (draft)": ["Clear problem focus in the brief" if _has(BRIEF_ELEMENTS[1]["patterns"], text) else "Founder-led product with direct customer access (assumed — validate)",
                              "Defined launch feature set" if len(features) >= 5 else "Lean initial scope keeps v1 achievable"],
        "Weaknesses (draft)": [f"{len(missing)} brief elements missing — discovery must close these before build" if missing else "Few structural gaps in the brief",
                               "No success metrics yet" if not _has(BRIEF_ELEMENTS[9]["patterns"], text) else "Metrics exist but baselines unknown"],
        "Opportunities (draft)": [f"Underserved niches inside {industry} — identify via competitor gap analysis (see research tasks)",
                                  "Phase-2 expansion: " + (", ".join(features[features['moscow'] == 'Could']['feature'].head(3)) if len(features) and (features['moscow'] == 'Could').any() else "adjacent features once v1 proves demand")],
        "Threats (draft)": ["Established competitors with larger marketing budgets (see competitor categories)",
                            "Scope growth during build if change control is not agreed in the proposal"],
    }
    research_tasks = [
        "Interview 5–8 target customers: current workaround, frustrations, willingness to pay.",
        "Map the top 4–6 competitors in each category above: features, pricing, reviews, gaps.",
        "Collect 20–30 real user reviews of competitor products; mine them for unmet needs.",
        "Validate the draft personas and segments against interview findings; rewrite with real names/quotes.",
        "Confirm market sizing from a citable source (industry report / statistics bureau) before quoting any number in a proposal.",
    ]

    # ---- solution blueprint ----
    has_mobile = "mobile" in detected_keys
    layers = [
        {"layer": "Presentation", "plan": ("Responsive web app" + (" + cross-platform mobile app (iOS/Android)" if has_mobile else "")),
         "notes": "Design system first (components, brand) so web/mobile stay consistent."},
        {"layer": "Application / API", "plan": "Modular backend API serving web (and mobile); role-based access control",
         "notes": "One API for all clients keeps business rules in a single place."},
        {"layer": "Data", "plan": "Relational database (PostgreSQL or MySQL) + file storage for uploads; daily automated backups",
         "notes": "Data model designed around the core entities found in the brief: " + ", ".join(roles[:3]) + "."},
        {"layer": "Integrations", "plan": ", ".join([f for f in ["Payment gateway", "SMS gateway", "Email service", "Maps"] if
                (f == "Payment gateway" and "payments" in detected_keys) or (f == "SMS gateway" and "notifications" in detected_keys) or
                (f == "Email service" and "notifications" in detected_keys) or (f == "Maps" and "maps" in detected_keys)]) or "None confirmed yet — see missing details",
         "notes": "Each integration needs client-owned accounts and sandbox access during build."},
        {"layer": "Infrastructure", "plan": "Cloud hosting with staging + production environments, CI/CD pipeline, uptime monitoring",
         "notes": "Staging mirrors production so the client approves exactly what ships."},
        {"layer": "Security & quality", "plan": "HTTPS everywhere, hashed passwords, input validation, audit log for admin actions; QA on every release",
         "notes": "Security requirements scale up if payments or health/personal data are in scope (see risks)."},
        {"layer": "Analytics", "plan": "Event tracking for the agreed launch KPIs + admin reports",
         "notes": "Instrument from day one — retrofitting analytics loses the launch baseline."},
    ]
    stack_options = [
        {"option": "A — Rapid monolith (Laravel / WordPress-class)", "fit": "Smallest budget, content-heavy, simple workflows",
         "tradeoffs": "Fastest to launch; harder to scale complex features and mobile APIs later."},
        {"option": "B — Modern web stack (React/Next.js + Node or Laravel API + PostgreSQL/MySQL)", "fit": "Most business platforms: dashboards, bookings, payments, growth expected",
         "tradeoffs": "Balanced cost, hireability and scalability. Recommended default for this brief."},
        {"option": "C — Cross-platform mobile-first (Flutter + API backend)", "fit": "Mobile is the primary channel; both app stores at launch",
         "tradeoffs": "One codebase for iOS+Android; web becomes a companion. Higher design/QA surface."},
    ]
    recommendation = ("C — mobile is explicitly in scope; pair it with the option-B API backend."
                      if has_mobile else
                      "B — fits the detected feature set (accounts, core transactions, admin, reports) with room to grow.")
    modules = sorted(set(features["category"].tolist())) if len(features) else []

    # ---- user flows ----
    def flow(name, steps):
        mermaid_lines = ["flowchart TD"]
        ids = []
        for i, s in enumerate(steps):
            nid = f"S{i}"
            ids.append(nid)
            mermaid_lines.append(f'    {nid}["{s}"]')
        for a, b in zip(ids, ids[1:]):
            mermaid_lines.append(f"    {a} --> {b}")
        return {"name": name, "steps": steps, "mermaid": "\n".join(mermaid_lines)}
    core_steps = ["Land on home / listing page"]
    if "search" in detected_keys:
        core_steps.append("Search & filter")
    if "catalog" in detected_keys:
        core_steps.append("View service / product details")
    if "auth" in detected_keys:
        core_steps.append("Register / log in")
    if "booking" in detected_keys:
        core_steps += ["Choose slot & confirm booking", "Receive confirmation"]
    if "cart" in detected_keys:
        core_steps.append("Add to cart")
    if "checkout" in detected_keys:
        core_steps.append("Checkout")
    if "payments" in detected_keys:
        core_steps.append("Pay online")
        core_steps.append("Payment success / failure handling")
    if "ratings" in detected_keys:
        core_steps.append("Rate & review after completion")
    if "notifications" in detected_keys:
        core_steps.append("Get SMS / email updates along the way")
    flows = [flow("Primary customer journey", core_steps)]
    if "auth" in detected_keys:
        flows.append(flow("Account flow", ["Open sign-up", "Enter details", "Verify (email/SMS)", "Log in", "Reach role dashboard", "Manage profile & settings"]))
    if "dashboard" in detected_keys:
        flows.append(flow("Admin / operations flow", ["Admin logs in", "Review new bookings / orders", "Assign / approve / resolve exceptions", "View reports", "Export data"]))
    if "payments" in detected_keys:
        flows.append(flow("Payment flow", ["Order total shown", "Choose payment method", "Redirect to gateway", "Gateway confirms", "Order marked paid + receipt sent", "Failed payment -> retry / pay on delivery"]))

    # ---- estimation (Phase 1: waterfall + Monte Carlo range) ----
    est = estimate(features, completeness, meta, elicitation=elicitation,
                   risks=risks, industry=industry,
                   draws=int(meta.get("mc_draws", 10000) or 10000))
    if stated_weeks and est["likely_weeks"] > float(stated_weeks):
        risk("Client timeline is shorter than the estimated build", f"Brief implies ~{stated_weeks} week(s); the P80 capacity-feasibility duration is {est['duration']['p80']['weeks_computed']} weeks computed ({est['likely_weeks']} rounded up) at team size {meta.get('team_size', 3)} and focus factor {est['duration']['focus_factor']}.",
             "Either the launch date slips or scope/quality is cut silently.",
             "Negotiate before signing: phase the scope (Must-only v1), enlarge the team, or move the date. Put the agreed option in writing.", "High")
        # Re-classify so the schedule risk is in the model (in_spread, no EMV).
        est["risks_classified"] = classify_risks(risks)

    in_scope = features["feature"].tolist() if len(features) else []
    out_scope = ["Native iOS/Android apps (unless listed in features)", "Content writing & product photography",
                 "Paid marketing / SEO campaigns", "Hardware, devices & third-party subscription fees",
                 "Data migration from legacy systems (unless scoped after audit)", "Features listed as Won't/Could in a later phase"]
    assumptions = ["Client provides content, brand assets and third-party account access on schedule.",
                   "One decision maker approves each phase within 3 working days.",
                   "Estimates assume the detected feature set; new features are estimated as change requests.",
                   f"Day rate {meta.get('currency', 'BDT')} {meta.get('day_rate', 8000):,} is a user-supplied blended rate for an internal estimate only (excludes margin, tax, hosting, licences, third-party fees, post-go-live support); team size {meta.get('team_size', 3)}, focus factor {meta.get('focus_factor', 0.8)}.",
                   "Estimate is uncalibrated (no historical delivery data); the P50-P80 range is the output, not a point figure or quote.",
                   "Management reserve is not included; it is a commercial decision for a human."]

    res = {
        "industry": industry, "completeness": completeness,
        "completeness_detail": completeness_detail, "elicitation_register": elicitation,
        "found": found, "missing": missing,
        "roles": roles, "features": features, "unclassified": unclassified,
        "vague_hits": vague_hits, "risks": risks, "segments": segments, "personas": personas,
        "swot": swot, "competitor_categories": COMPETITOR_CATEGORIES.get(industry, COMPETITOR_CATEGORIES["General / SaaS"]),
        "research_tasks": research_tasks, "layers": layers, "stack_options": stack_options,
        "recommendation": recommendation, "modules": modules, "flows": flows,
        "estimate": est, "in_scope": in_scope, "out_scope": out_scope, "assumptions": assumptions,
        "industry_pack": INDUSTRY_PACKS.get(industry, INDUSTRY_PACKS["General / SaaS"]),
        "nfrs": build_nfrs(detected_keys, industry, text),
        "entities": sorted({e for k in detected_keys for e in FEATURE_ENTITIES.get(k, [])}),
    }
    # ---- v2.1 layers (derived from the findings above; v2.0 numbers unchanged) ----
    res["risks"] = enrich_risk_scoring(res["risks"])
    res["traceability"] = build_traceability(res, text)
    res["process_model"] = build_process_model(res, text)
    res["pert"] = build_pert(res, meta)
    res["stakeholders"] = build_stakeholders(res, text)
    res["change_register"] = build_change_register(res, meta)
    res["evidence_register"] = build_evidence_register(res, meta)
    res["readiness"] = build_readiness(res, res["traceability"], res["pert"], res["stakeholders"])
    res["scope"] = build_scope(res)
    res["acd_log"] = build_acd_log(res, meta, text)
    res["facts"] = build_facts(res, meta)
    res["artefacts"] = build_artefact_register()
    # ---- Phase 2: traceability graph, health, ADR/benefits (Draft) ----
    res["traceability_graph"] = build_graph(res)
    res["traceability_validation"] = validate_graph(res["traceability_graph"])
    res["traceability_health"] = res["traceability_validation"]["health"]
    res["adr_register"] = build_adr_register(res)
    res["benefits_register"] = build_benefits_register(res)
    res["project_model"] = build_project_model(res, meta, text)
    return res


def _feature_rows(features) -> list:
    """Normalise a features DataFrame / list of dicts to plain rows."""
    if features is None:
        return []
    if hasattr(features, "iterrows"):
        return [dict(r) for _, r in features.iterrows()]
    return [dict(r) for r in features]


def estimate_from_features(features, meta: dict, elicitation=None, risks=None,
                           industry: str = "", overheads=None, draws: int = 10000) -> dict:
    """Phase-1 estimate for an explicit feature set (pipeline + Scope Studio).
    draws defaults to the production 10,000; tests may pass fewer (seeded, so
    assertions stay deterministic — percentile precision is lower, noted)."""
    return build_estimate(_feature_rows(features), elicitation or [], risks or [],
                          meta, industry=industry, overheads=overheads, draws=draws)


def estimate_from_dev(dev_days: float, completeness: float, meta: dict,
                      design_pct: float = None, qa_pct: float = None, pm_pct: float = None,
                      contingency_pct: float = None, deployment_pct: float = None) -> dict:
    """Compatibility wrapper for aggregate what-ifs.

    The old flat-contingency / arbitrary low-high arithmetic is gone: the
    aggregate is treated as one medium-uncertainty item and run through the
    same waterfall + Monte Carlo model. contingency_pct is accepted for
    signature compatibility and IGNORED (contingency is derived, not set).
    Prefer estimate_from_features() whenever the feature set is known."""
    overheads = [dict(o) for o in DEFAULT_OVERHEADS]
    for key, val in (("ba_design", design_pct), ("qa", qa_pct), ("pm", pm_pct),
                     ("deployment_uat_training", deployment_pct)):
        if val is not None:
            for o in overheads:
                if o["key"] == key:
                    o["pct"] = float(val)
    rows = [{"key": "_aggregate", "feature": "Edited scope (aggregate)",
             "moscow": "", "dev_days": float(dev_days), "provenance": "assumed"}]
    # One synthetic medium-uncertainty driver so the spread is explicit.
    elic = [{"element_key": "content"}, {"element_key": "design"}]
    return build_estimate(rows, elic, [], meta, overheads=overheads)


def estimate(features, completeness: float, meta: dict, elicitation=None,
             risks=None, industry: str = "", draws: int = 10000) -> dict:
    """Pipeline estimate for a detected feature set."""
    return estimate_from_features(features, meta, elicitation=elicitation,
                                  risks=risks, industry=industry, draws=draws)


def build_scope(res: dict) -> dict:
    """Explicit scope in / out with provenance. Won't and Could are named,
    not silently dropped."""
    feats = res["features"]
    rows = _feature_rows(feats)
    in_scope = [{"item": r["feature"], "moscow": r["moscow"], "provenance": "stated",
                 "evidence": r.get("evidence", "")} for r in rows if r["moscow"] != "Won't"]
    wont = [{"item": r["feature"], "moscow": "Won't", "provenance": "assumed",
             "reason": "Explicitly excluded from v1 by MoSCoW priority; re-scope as a change request."}
            for r in rows if r["moscow"] == "Won't"]
    could = [{"item": r["feature"], "moscow": "Could", "provenance": "stated",
              "reason": "In the estimate at Could priority; first candidate to phase to v2 if budget/date forces a cut."}
             for r in rows if r["moscow"] == "Could"]
    out_scope = [{"item": item, "provenance": "assumed",
                  "reason": "Standard exclusion unless explicitly scoped and priced after discovery."}
                 for item in res["out_scope"]] + wont
    return {"in_scope": in_scope, "out_of_scope": out_scope,
            "could_phase_candidates": could,
            "note": "Exclusions are part of the scope. Anything not listed as in scope is out of scope "
                    "until added by an approved change request."}


def build_acd_log(res: dict, meta: dict, text: str) -> dict:
    """Assumptions / Constraints / Dependencies / Decisions logs."""
    detail = res["completeness_detail"]
    by_key = {r["key"]: r for r in detail["elements"]}
    assumptions = [{"id": f"ASM-{i+1:03d}", "statement": a, "provenance": "assumed",
                    "status": "Draft — confirm in discovery"}
                   for i, a in enumerate(res["assumptions"])]
    for g in res["elicitation_register"]:
        assumptions.append({"id": f"ASM-{len(assumptions)+1:03d}",
                            "statement": f"Default for open gap {g['id']} ({g['element']}): {g['default_assumption']}",
                            "provenance": "assumed", "status": "Draft — confirm in discovery"})
    constraints = []
    if meta.get("stated_weeks"):
        constraints.append({"id": "CON-001", "statement": f"Client's hoped timeline: ~{meta['stated_weeks']} weeks (from the brief).",
                            "provenance": "stated", "status": "Draft — confirm if fixed or aspirational"})
    if by_key.get("platforms", {}).get("status") == "specified":
        constraints.append({"id": f"CON-{len(constraints)+1:03d}",
                            "statement": "Platforms named in the brief are treated as launch scope.",
                            "provenance": "stated", "status": "Draft — confirm in discovery"})
    if by_key.get("budget", {}).get("status") != "specified":
        constraints.append({"id": f"CON-{len(constraints)+1:03d}",
                            "statement": "Budget range not specified; affordability of the P50-P80 range is untested.",
                            "provenance": "inferred", "status": "Open"})
    dependencies = [
        {"id": "DEP-001", "statement": "Client provides content, brand assets and third-party account/API access on schedule.",
         "provenance": "assumed", "owner_role": "Client sponsor / operations lead", "status": "Draft"},
        {"id": "DEP-002", "statement": "One named client decision maker approves each phase (assumed within 3 working days).",
         "provenance": "assumed", "owner_role": "Client sponsor", "status": "Draft"},
        {"id": "DEP-003", "statement": "Payment/SMS gateway accounts, sandbox access and settlement ownership confirmed before build (where in scope).",
         "provenance": "assumed", "owner_role": "Client sponsor / finance owner", "status": "Draft"},
    ]
    decisions = [dict(d, provenance="inferred") for d in
                 res.get("stakeholders", {}).get("decision_log", [])]
    return {"assumptions": assumptions, "constraints": constraints,
            "dependencies": dependencies, "decisions": decisions}


def build_facts(res: dict, meta: dict) -> list:
    """Provenance-tagged facts: stated / inferred / assumed / confirmed.
    Nothing generated is 'confirmed' — only a human can confirm."""
    detail = res["completeness_detail"]
    facts = [
        {"fact": f"Industry: {res['industry']}",
         "provenance": "assumed" if meta.get("industry") in (None, "Auto") else "stated",
         "source": "Keyword pattern match on the brief (override in the sidebar)"
                   if meta.get("industry") in (None, "Auto") else "Set by the user"},
        {"fact": f"Brief coverage: {detail['coverage_label']}; verdict: {detail['estimability_verdict']}",
         "provenance": "inferred", "source": detail["detection_disclosure"]},
        {"fact": f"Roles detected: {', '.join(res['roles'])}",
         "provenance": "stated", "source": "Role wording in the brief"},
        {"fact": f"Recommended approach: {res['recommendation']}",
         "provenance": "inferred", "source": "Detected platforms/features; trade-offs listed for human decision"},
        {"fact": f"Estimate P50 {res['estimate']['p50_days']} / P80 {res['estimate']['p80_days']} person-days",
         "provenance": "assumed", "source": res["estimate"]["method"]},
    ]
    for r in _feature_rows(res["features"]):
        facts.append({"fact": f"Feature in scope: {r['feature']} ({r['moscow']}, {r['dev_days']} dev-days benchmark)",
                      "provenance": "stated",
                      "source": f"Brief evidence: {r.get('evidence', '')} | MoSCoW + days: catalogue assumption"})
    for risk in res["risks"]:
        facts.append({"fact": f"Risk: {risk['risk']}", "provenance": "inferred",
                      "source": risk["evidence"]})
    return facts


def build_artefact_register() -> list:
    """Every generated artefact starts as Draft. Only a human review moves
    it to Reviewed/Approved; exports must never claim Final while Draft."""
    names = ["Scope & Approach (Draft)", "Requirements (BRD)", "Research scaffold",
             "User flows", "Feature/scope catalogue", "Elicitation & risk register",
             "Estimate (waterfall + range)", "Acceptance criteria", "Industry pack & NFRs",
             "Traceability matrix", "AS-IS/TO-BE process model",
             "Stakeholders/RACI/change control", "Evidence & risk register",
             "Three-point estimate & assumptions", "ProjectModel JSON"]
    return [{"artefact": n, "status": "Draft", "reviewed_by": None, "reviewed_on": None}
            for n in names]


def _jsonable(obj):
    if hasattr(obj, "to_dict"):
        return obj.to_dict("records")
    if isinstance(obj, dict):
        return {k: _jsonable(v) for k, v in obj.items() if k != "project_model"}
    if isinstance(obj, (list, tuple)):
        return [_jsonable(v) for v in obj]
    if isinstance(obj, (str, int, float, bool)) or obj is None:
        return obj
    return str(obj)


def build_project_model(res: dict, meta: dict, brief_text: str = "") -> dict:
    """Single JSON-serialisable ProjectModel (schema_version 1). All
    artefacts render from this; save/load via project_model.py."""
    meta = dict(meta or {})
    model = {
        "schema_version": 1,
        "tool": "ScopeIQ",
        "status": "Draft",
        "brief": {"sha256": hashlib.sha256((brief_text or "").encode("utf-8")).hexdigest(),
                  "word_count": len((brief_text or "").split())},
        "meta": {k: meta.get(k) for k in ("client_name", "industry", "currency",
                                          "day_rate", "team_size", "stated_weeks",
                                          "focus_factor")},
        "industry": res["industry"],
        "completeness": res["completeness_detail"],
        "elicitation_register": res["elicitation_register"],
        "facts": res["facts"],
        "roles": res["roles"],
        "features": _feature_rows(res["features"]),
        "unclassified_mentions": res["unclassified"],
        "vague_hits": res["vague_hits"],
        "risks": res["estimate"]["risks_classified"],
        "scope": res["scope"],
        "acd_log": res["acd_log"],
        "estimate": {k: v for k, v in res["estimate"].items() if k != "risks_classified"},
        "nfrs": res.get("nfrs", []),
        "entities": res.get("entities", []),
        "traceability_summary": {"counts": res["traceability"]["counts"],
                                 "validation_coverage_pct": res["traceability"]["validation_coverage_pct"],
                                 "gaps": res["traceability"]["gaps"]},
        "traceability_graph": res.get("traceability_graph", {}),
        "traceability_health": res.get("traceability_health", {}),
        "traceability_issues": res.get("traceability_validation", {}).get("issues", []),
        "adr_register": res.get("adr_register", []),
        "benefits_register": res.get("benefits_register", []),
        "pack_tiers": PACK_TIERS,
        "document_control": {"version": "0.1-draft", "status": "Draft",
                             "generated_on": "TO CONFIRM"},
        "artefacts": res["artefacts"],
        "honesty": {
            "no_invented_market_facts": "No market sizes, competitor names/prices or regulatory "
                                        "conclusions are generated.",
            "estimate_status": "Uncalibrated P50-P80 range at a user-supplied rate; not a price, "
                               "quote or delivery-date commitment.",
            "human_decisions": "Scope approval, pricing, risk acceptance and sign-off remain human acts.",
        },
    }
    return _jsonable(model)


# --------------------------------------------------------------------------
# 3b. v2.1 — TRACEABILITY, PROCESS, PERT, STAKEHOLDERS, EVIDENCE, READINESS
#     (ChatGPT + Gemini critique upgrades. Everything here is derived from
#     the rule engine's own findings — no new invented facts, and the v2.0
#     completeness / feature / risk / estimate arithmetic is untouched.)
# --------------------------------------------------------------------------
_FEATURE_KEY_BY_NAME = {f["name"]: f["key"] for f in FEATURE_CATALOG}


def gwt_acceptance(feature: str, criteria: list) -> list:
    """Present acceptance criteria in Given/When/Then form. The criterion text
    itself is unchanged — it becomes the Then clause, so nothing is invented."""
    out = []
    for ac in criteria:
        ac = ac.strip()
        if not ac:
            continue
        then = ac[0].lower() + ac[1:] if len(ac) > 1 else ac.lower()
        out.append(
            f"Given the '{feature}' capability is deployed with its dependencies, "
            f"when a user exercises it in normal operation, then {then}.")
    return out


def _uat_cases(feature: str, criteria: list, start: int) -> list:
    """Derive one UAT test case per acceptance criterion, with an expected
    result a client tester can pass/fail."""
    cases = []
    for i, ac in enumerate(criteria):
        ac = ac.strip()
        if not ac:
            continue
        cases.append({
            "id": f"TC-{start + len(cases):03d}", "feature": feature,
            "scenario": f"Verify: {ac}",
            "steps": f"1) Open the '{feature}' flow as the relevant role. "
                     f"2) Perform the action the criterion describes. "
                     f"3) Observe the result and any message/audit entry.",
            "expected_result": ac, "status": "Not run"})
    return cases


def build_traceability(res: dict, text: str) -> dict:
    """Objective -> BR -> FR/NFR -> user story -> AC -> test case matrix,
    with gap flags (no AC, no justification, objective without requirement,
    requirement without test)."""
    found = {f["element"]: f["evidence"] for f in res["found"]}
    missing_labels = {m["element"] for m in res["missing"]}
    feats = res["features"]

    objectives = []
    if "Problem statement" in found:
        objectives.append({"id": "OBJ-001", "objective": "Resolve the problem stated in the brief",
                           "evidence": found["Problem statement"], "source": "client-provided"})
    if "Business goals / objectives" in found:
        objectives.append({"id": f"OBJ-{len(objectives)+1:03d}",
                           "objective": "Achieve the business goal stated in the brief",
                           "evidence": found["Business goals / objectives"], "source": "client-provided"})
    if "Success metrics / KPIs" in found:
        objectives.append({"id": f"OBJ-{len(objectives)+1:03d}",
                           "objective": "Hit the success metrics stated in the brief",
                           "evidence": found["Success metrics / KPIs"], "source": "client-provided"})
    if not objectives:
        objectives.append({"id": "OBJ-001",
                           "objective": "UNSTATED — brief gives no problem, goal or success metric; "
                                        "confirm the business objective in discovery before build",
                           "evidence": "", "source": "needs-validation"})

    # Business requirements: one per objective, plus one per scope-shaping
    # brief element that is present (users / platforms / integrations).
    brs = []
    for obj in objectives:
        brs.append({"id": f"BR-{len(brs)+1:03d}", "objective_id": obj["id"],
                    "requirement": obj["objective"], "evidence": obj["evidence"],
                    "status": "Needs validation" if obj["source"] == "needs-validation" else "Stated in brief"})
    element_brs = {
        "Target users / customers": "Serve the target users named in the brief",
        "Platforms (web / iOS / Android)": "Deliver on the platforms named in the brief",
        "Integrations / third-party services": "Integrate with the third-party services named in the brief",
        "Feature / requirement list": "Provide the feature set requested in the brief",
    }
    for label, statement in element_brs.items():
        if label in found:
            brs.append({"id": f"BR-{len(brs)+1:03d}", "objective_id": objectives[0]["id"],
                        "requirement": statement, "evidence": found[label], "status": "Stated in brief"})
    feature_br = next((b for b in brs if b["requirement"].startswith("Provide the feature set")),
                      brs[0] if brs else None)

    rows, gaps, ac_counter, tc_counter = [], [], 1, 1
    has_objective = objectives[0]["source"] == "client-provided"
    for i, (_, r) in enumerate(feats.iterrows()):
        fr_id = f"FR-{i+1:03d}"
        criteria = [a for a in str(r["acceptance_criteria"]).split(" | ") if a.strip()]
        stories = [s for s in str(r["user_stories"]).split(" | ") if s.strip()]
        ac_ids = [f"AC-{ac_counter + j:03d}" for j in range(len(criteria))]
        ac_counter += len(criteria)
        cases = _uat_cases(r["feature"], criteria, tc_counter)
        tc_counter += len(cases)
        flags = []
        if not criteria:
            flags.append("Requirement without acceptance criteria")
        if not cases:
            flags.append("Requirement without test case")
        if not has_objective:
            flags.append("Feature without a stated business objective (justification = brief evidence only)")
        if not str(r["evidence"]).strip():
            flags.append("Feature without brief evidence")
        rows.append({
            "objective_id": feature_br["objective_id"] if feature_br else "",
            "br_id": feature_br["id"] if feature_br else "",
            "requirement_id": fr_id, "requirement": r["feature"], "type": "Functional",
            "moscow": r["moscow"], "user_story": stories[0] if stories else "",
            "ac_ids": ", ".join(ac_ids), "ac_count": len(criteria),
            "gwt_acceptance": gwt_acceptance(r["feature"], criteria),
            "test_cases": cases, "tc_ids": ", ".join(c["id"] for c in cases),
            "evidence": r["evidence"], "status": "Traced" if not flags else "Gap flagged",
            "flags": "; ".join(flags)})
        for fl in flags:
            gaps.append({"gap": fl, "item": f"{fr_id} {r['feature']}"})

    for j, nfr in enumerate(res.get("nfrs", [])):
        nfr_id = f"NFR-{j+1:03d}"
        ac_id = f"AC-{ac_counter:03d}"; ac_counter += 1
        cases = _uat_cases(f"NFR — {nfr['area']}", [nfr["requirement"]], tc_counter)
        tc_counter += len(cases)
        rows.append({
            "objective_id": objectives[0]["id"], "br_id": brs[0]["id"] if brs else "",
            "requirement_id": nfr_id, "requirement": f"{nfr['area']}: {nfr['requirement']}",
            "type": "Non-functional", "moscow": "Must", "user_story": nfr["why"],
            "ac_ids": ac_id, "ac_count": 1,
            "gwt_acceptance": gwt_acceptance(f"NFR — {nfr['area']}", [nfr["requirement"]]),
            "test_cases": cases, "tc_ids": ", ".join(c["id"] for c in cases),
            "evidence": "Generated from detected features/industry — confirm the measurable target in discovery",
            "status": "Traced", "flags": ""})

    # Objective without any requirement serving it (e.g. metrics objective but
    # no reporting feature detected).
    served = {row["objective_id"] for row in rows}
    for obj in objectives:
        if obj["id"] not in served and not any(b["objective_id"] == obj["id"] for b in brs):
            gaps.append({"gap": "Objective without requirement", "item": f"{obj['id']} {obj['objective']}"})
    if any("Success metrics" in o["objective"] for o in objectives) and len(feats) and \
            not feats["feature"].str.contains("Reports", case=False).any():
        gaps.append({"gap": "Objective without requirement",
                     "item": "Success-metrics objective has no reporting/analytics feature to measure it"})
    for label in ("Business goals / objectives", "Problem statement"):
        if label in missing_labels and len(feats):
            gaps.append({"gap": "Objective without requirement",
                         "item": f"'{label}' missing from the brief — features trace to evidence, not to a stated objective"})

    if not has_objective:
        gaps.append({"gap": "Objective without requirement",
                     "item": "OBJ-001 is unstated (no problem/goal/metric in the brief) — "
                             "nothing can trace to a business objective until discovery confirms one"})
    fr_rows = [r for r in rows if r["type"] == "Functional"]
    covered = sum(1 for r in fr_rows if r["ac_count"] and r["tc_ids"])
    coverage = round(covered / len(fr_rows) * 100, 1) if fr_rows else 0.0
    return {"objectives": objectives, "business_requirements": brs, "rows": rows,
            "gaps": gaps, "validation_coverage_pct": coverage,
            "counts": {"objectives": len(objectives), "br": len(brs),
                       "fr": len(fr_rows), "nfr": len(rows) - len(fr_rows),
                       "ac": ac_counter - 1, "tc": tc_counter - 1, "gaps": len(gaps)}}


_MANUAL_HINTS = [
    (r"\bphone calls?\b", "Work arrives and is coordinated by phone"),
    (r"\bnotebooks?\b|\bregisters?\b|\bpaper\b", "Records kept in notebooks/registers (paper)"),
    (r"\bspreadsheet|\bexcel\b", "Tracking done in spreadsheets"),
    (r"\bmanual(ly)?\b", "Manual process steps described in the brief"),
    (r"\bwhatsapp\b|\bmessenger\b", "Coordination over chat apps"),
    (r"\blosing track\b|\bmistakes happen\b|\btakes too long\b|\bslow\b", "Errors / delays in the current process"),
    (r"\bone by one\b", "Staff contacted one by one to find availability"),
]


def build_process_model(res: dict, text: str) -> dict:
    """AS-IS (from the brief's own pain evidence) vs TO-BE (from the generated
    primary flow), improvement table labelled illustrative, BPMN-2.0-style
    structured text + Mermaid for both."""
    actors = list(res["roles"])
    bottlenecks = []
    for pat, label in _MANUAL_HINTS:
        ev = _find([pat], text)
        if ev:
            bottlenecks.append({"bottleneck": label, "evidence": ev})
    pain_points = [p["pain_points"] for p in res["personas"] if p.get("pain_points")]
    found = {f["element"]: f["evidence"] for f in res["found"]}
    asis_steps = []
    if bottlenecks:
        asis_steps = [b["bottleneck"] for b in bottlenecks]
    if "Problem statement" in found:
        asis_steps.insert(0, "Problem occurs in current operations (see evidence)")
    if not asis_steps:
        asis_steps = ["Current process not described in the brief — map it in discovery "
                      "(actors, steps, handoffs, cycle time) before finalising scope"]
    primary = res["flows"][0] if res["flows"] else {"name": "Primary customer journey", "steps": []}
    tobe_steps = list(primary["steps"])

    def mermaid(title, steps, lane):
        lines = ["flowchart TD", f'    subgraph {lane}["{title}"]']
        ids = []
        for i, s in enumerate(steps):
            nid = f"{lane}{i}"
            ids.append(nid)
            safe = s.replace('"', "'")
            lines.append(f'        {nid}["{safe}"]')
        for a, b in zip(ids, ids[1:]):
            lines.append(f"        {a} --> {b}")
        lines.append("    end")
        return "\n".join(lines)

    def bpmn_text(title, steps, actor_list):
        lines = [f"BPMN 2.0 (structured text) — {title}",
                 f"Pool: Client organisation | Lanes: {', '.join(actor_list) or 'TBC'}",
                 "Start event: Need arises"]
        for i, s in enumerate(steps, 1):
            lines.append(f"  Task {i}: {s}")
        lines.append("End event: Need fulfilled / recorded")
        lines.append("Gateways, timers and message flows to be confirmed in discovery workshops.")
        return "\n".join(lines)

    improvement = [
        {"measure": "Manual coordination steps (counted from brief evidence vs generated flow)",
         "as_is": f"{len(asis_steps)} step(s) evidenced in the brief",
         "to_be": f"{len(tobe_steps)} step(s) in the primary digital flow",
         "direction": "Fewer manual steps expected — illustrative only, validate in discovery"},
        {"measure": "Handoffs between people/systems",
         "as_is": "Phone/chat/paper handoffs (see bottlenecks)" if bottlenecks else "Not described — map in discovery",
         "to_be": "System-mediated handoffs with notifications and an audit trail",
         "direction": "Fewer untracked handoffs — illustrative"},
        {"measure": "Cycle time (request to confirmation)",
         "as_is": "Not measured in the brief — baseline it in discovery",
         "to_be": "Target to agree with the client once the AS-IS baseline exists",
         "direction": "Down (target TBD with client) — no figure invented"},
        {"measure": "Record accuracy / traceability",
         "as_is": "Paper/chat records; errors described in the brief" if bottlenecks else "Unknown — ask in discovery",
         "to_be": "Single system of record; every change audit-logged",
         "direction": "Up — illustrative"},
    ]
    return {"actors": actors, "pain_points": pain_points, "bottlenecks": bottlenecks,
            "as_is_steps": asis_steps, "to_be_steps": tobe_steps,
            "as_is_mermaid": mermaid("AS-IS process", asis_steps, "ASIS"),
            "to_be_mermaid": mermaid("TO-BE process", tobe_steps, "TOBE"),
            "as_is_bpmn": bpmn_text("AS-IS", asis_steps, actors),
            "to_be_bpmn": bpmn_text("TO-BE", tobe_steps, actors),
            "improvement": improvement,
            "note": "AS-IS is built only from pain evidence quoted in the brief; TO-BE is the generated "
                    "primary flow. Improvement rows are directional/illustrative until discovery "
                    "baselines the current cycle time — no savings figure is invented."}


def build_pert(res: dict, meta: dict) -> dict:
    """Three-point view over the Phase-1 estimate. There is ONE estimate now:
    per-feature O/M/P with spread driven by linked open questions + flags,
    seeded Beta-PERT Monte Carlo P50/P80, derived contingency. (Named
    build_pert for compatibility; without a critical-path model this is a
    three-point estimate, not PERT scheduling.)"""
    est = res["estimate"]
    rows = [{"feature": r["feature"], "moscow": r["moscow"],
             "optimistic": r["optimistic_days"], "most_likely": r["most_likely_days"],
             "pessimistic": r["pessimistic_days"], "pert_expected": r["expected_days"],
             "uncertainty_class": r["uncertainty_class"],
             "linked_open_questions": ", ".join(r["linked_open_questions"]) or "—",
             "flags": "; ".join(r["flags"]) or "—",
             "spread": round(r["pessimistic_days"] - r["optimistic_days"], 1)}
            for r in est["three_point"]]
    team = max(int(meta.get("team_size", 3) or 3), 1)
    days_by_name = {r["feature"]: float(r["dev_days"]) for r in _feature_rows(res["features"])}
    deps_by_name = {r["feature"]: [d.strip() for d in str(r.get("depends_on", "")).split(",") if d.strip()]
                    for r in _feature_rows(res["features"])}

    def chain(name, seen=None):
        seen = seen or set()
        if name in seen or name not in days_by_name:
            return 0.0
        seen.add(name)
        return days_by_name[name] + max([chain(d, seen) for d in deps_by_name.get(name, [])] or [0.0])

    critical = round(max([chain(n) for n in days_by_name] or [0.0]), 1)
    verdict = res["completeness_detail"]["estimability_verdict"]
    confidence = {"Estimable": "Medium", "Estimable with wide range": "Low-Medium",
                  "Not estimable": "Low — not estimable on this brief"}[verdict]
    assumptions = [
        "Most-likely (M) = catalogue benchmark dev-days (analyst assumption, uncalibrated).",
        "Optimistic/pessimistic spread per feature is driven by linked open questions and flags "
        "(integration / data unknown / regulatory / new tech), right-skewed; see each row's basis.",
        "Overheads are named waterfall lines (% of expected dev): "
        + ", ".join(f"{o['label']} {o['pct']:g}%" for o in est["overheads"]) + ".",
        f"Contingency {est['contingency_days']} days is DERIVED (P80 spread "
        f"{est['contingency_spread_days']} + discrete-risk EMV {est['contingency_discrete_emv_days']}); "
        "in_spread risks are excluded to avoid double counting. Management reserve: not included.",
        f"Duration: {est['duration']['formula']} with focus factor {est['duration']['focus_factor']}. "
        + est["duration"]["label"],
        f"Cost: {est['cost']['label']} Rate basis: {est['cost']['rate_basis']}",
        "Re-run after discovery closes the elicitation register; answering open questions narrows the range.",
    ]
    return {"rows": rows, "dev_expected_days": est["dev_expected_days"],
            "estimate": est, "confidence": confidence,
            "spread": {"basis": "per-feature, driven by open questions + flags"},
            "effort_person_days": est["p80_days"],
            "duration_weeks": est["likely_weeks"], "team_size": team,
            "critical_path_dev_days": critical, "assumptions": assumptions,
            "monte_carlo": est["monte_carlo"],
            "correlation_bounds": est["correlation_bounds"]}


def build_stakeholders(res: dict, text: str) -> dict:
    """Stakeholder register from detected roles + delivery side, RACI,
    seeded decision log, and a change-impact table (add/remove each feature)."""
    register = []
    role_map = {
        "Customer / service user": ("High", "Medium", "Core users — validate flows and pricing with them in discovery/UAT"),
        "Service provider / seller": ("High", "Medium", "Supply side — onboarding, earnings clarity and daily usability decide adoption"),
        "Administrator / operations": ("High", "High", "Run the platform daily — exceptions, reports and audit needs"),
        "Guest visitor": ("Medium", "Low", "First impressions — landing clarity and trust signals"),
    }
    for role in res["roles"]:
        interest, influence, note = role_map.get(role, ("Medium", "Medium", "Confirm role in discovery"))
        register.append({"stakeholder": role, "interest": interest, "influence": influence,
                         "engagement": note, "source": "Detected in brief"})
    named_decider = _find([r"\bmanager will approve", r"\bfounder", r"\bdecision maker", r"\bapprov\w* (the|all)"], text)
    register.append({"stakeholder": "Client sponsor / decision maker",
                     "interest": "High", "influence": "High",
                     "engagement": "Approves scope, designs, budget and go-live; single point for change approval",
                     "source": f"Brief evidence: {named_decider}" if named_decider
                               else "Not named in the brief — name one person before kickoff"})
    for name, note in [("Business Analyst (delivery)", "Owns requirements, traceability and change impact"),
                       ("Project Manager (delivery)", "Owns plan, estimate basis and risk register"),
                       ("Development team", "Builds to the traced requirements; flags infeasible scope early"),
                       ("QA / UAT testers (incl. client testers)", "Execute TC cases derived from acceptance criteria; sign off")]:
        register.append({"stakeholder": name, "interest": "High", "influence": "Medium",
                         "engagement": note, "source": "Delivery side (standard)"})
    raci = [
        {"activity": "Approve v1 scope & MoSCoW priorities", "responsible": "Business Analyst",
         "accountable": "Client sponsor", "consulted": "PM, Development team", "informed": "Operations, QA"},
        {"activity": "Approve designs / UX", "responsible": "Design + BA", "accountable": "Client sponsor",
         "consulted": "End users (sample)", "informed": "Development team"},
        {"activity": "Provide content, brand assets, integration accounts", "responsible": "Client sponsor / operations",
         "accountable": "Client sponsor", "consulted": "BA", "informed": "PM"},
        {"activity": "UAT execution & sign-off", "responsible": "QA + client testers",
         "accountable": "Client sponsor", "consulted": "BA", "informed": "PM, Development team"},
        {"activity": "Approve payments / refund policy (if payments in scope)", "responsible": "BA + operations",
         "accountable": "Client sponsor", "consulted": "Finance owner", "informed": "Development team"},
        {"activity": "Approve a change request (scope/cost/time impact)", "responsible": "BA (impact analysis)",
         "accountable": "Client sponsor", "consulted": "PM, Development team", "informed": "QA, Operations"},
        {"activity": "Go-live decision", "responsible": "PM", "accountable": "Client sponsor",
         "consulted": "BA, QA, Operations", "informed": "All stakeholders"},
    ]
    decisions = [
        {"id": "DEC-001", "decision": f"Solution approach: {res['recommendation']}",
         "basis": "Detected features/platforms in the brief", "status": "Proposed — client approval pending"},
        {"id": "DEC-002", "decision": "v1 scope = detected features at their MoSCoW priorities (Scope Studio edits are change requests)",
         "basis": "Brief evidence per feature (traceability matrix)", "status": "Proposed — client approval pending"},
        {"id": "DEC-003", "decision": "Estimate basis: three-point Monte Carlo range + named overhead waterfall + derived contingency (uncalibrated)",
         "basis": f"{res['completeness_detail']['coverage_label']}; verdict: {res['completeness_detail']['estimability_verdict']}",
         "status": "Proposed — client approval pending"},
    ]
    if any("mobile" in str(r["feature"]).lower() for _, r in res["features"].iterrows()):
        decisions.append({"id": f"DEC-{len(decisions)+1:03d}",
                          "decision": "Mobile build approach (cross-platform vs native) for iOS + Android",
                          "basis": "Both platforms requested; approach not stated in the brief",
                          "status": "Open — decide in discovery (estimate assumes cross-platform)"})
    for m in res["missing"]:
        if m["severity"] == "High":
            decisions.append({"id": f"DEC-{len(decisions)+1:03d}",
                              "decision": f"Close missing detail: {m['element']}",
                              "basis": m["question_to_ask"], "status": "Open — discovery question"})
    return {"register": register, "raci": raci, "decision_log": decisions}


def change_impact(res: dict, meta: dict, feature_name: str, action: str) -> dict:
    """Scope-impact analysis for adding/removing one feature, recomputed
    through the same Phase-1 estimate model (P80 basis)."""
    rows = _feature_rows(res["features"])
    pack = {name: days for name, days, _ in res["industry_pack"]["features"]}
    match = next((r for r in rows if r["feature"] == feature_name), None)
    if match:
        days = float(match["dev_days"])
        ac_count = len([a for a in str(match.get("acceptance_criteria", "")).split(" | ") if a.strip()])
        dependents = [r["feature"] for r in rows
                      if feature_name in [d.strip() for d in str(r.get("depends_on", "")).split(",")]]
        dependencies = [d.strip() for d in str(match.get("depends_on", "")).split(",") if d.strip()]
        new_rows = [r for r in rows if r["feature"] != feature_name] if action == "remove" else rows
    elif feature_name in pack:
        days, ac_count, dependents, dependencies = float(pack[feature_name]), 0, [], []
        new_rows = rows + [{"key": "_pack", "feature": feature_name, "moscow": "Should",
                            "dev_days": days, "provenance": "assumed"}] if action == "add" else rows
    else:
        return {"feature": feature_name, "action": action, "error": "Unknown feature"}
    delta = days if action == "add" else -days
    new_est = estimate_from_features(new_rows, meta, elicitation=res["elicitation_register"],
                                     risks=res["risks"], industry=res["industry"])
    base_est = res["estimate"]
    return {"feature": feature_name, "action": action, "dev_days_delta": delta,
            "effort_delta_days": round(new_est["p80_days"] - base_est["p80_days"], 1),
            "cost_delta": new_est["cost"]["p80_cost"] - base_est["cost"]["p80_cost"],
            "currency": meta.get("currency", "BDT"),
            "duration_delta_weeks": round(new_est["duration"]["p80"]["weeks_computed"]
                                          - base_est["duration"]["p80"]["weeks_computed"], 2),
            "affected_acceptance_criteria": ac_count,
            "dependent_features": dependents, "depends_on": dependencies,
            "basis": "P80 planned total, same model/seed; delta includes overhead + derived contingency movement.",
            "note": ("Removing a feature other features depend on forces those to be re-scoped too."
                     if action == "remove" and dependents else
                     "Re-run traceability and UAT cases after approving the change.")}


def build_change_register(res: dict, meta: dict) -> list:
    """Seeded change-request register: the impact of removing each detected
    feature or adding each industry-pack suggestion, pre-computed so a scope
    conversation starts from numbers, not opinions."""
    rows = []
    for i, (_, r) in enumerate(res["features"].iterrows()):
        imp = change_impact(res, meta, r["feature"], "remove")
        rows.append({"id": f"CR-{len(rows)+1:03d}", "change": f"Remove '{r['feature']}' from v1",
                     "status": "Template — not requested", **{k: imp[k] for k in
                     ("dev_days_delta", "effort_delta_days", "cost_delta", "duration_delta_weeks",
                      "affected_acceptance_criteria")},
                     "dependent_features": ", ".join(imp["dependent_features"]) or "—"})
    for name, _days, _why in res["industry_pack"]["features"]:
        imp = change_impact(res, meta, name, "add")
        rows.append({"id": f"CR-{len(rows)+1:03d}", "change": f"Add industry-pack feature '{name}'",
                     "status": "Template — not requested", **{k: imp[k] for k in
                     ("dev_days_delta", "effort_delta_days", "cost_delta", "duration_delta_weeks",
                      "affected_acceptance_criteria")},
                     "dependent_features": "—"})
    return rows


_RISK_SCORING = [
    ("Ambiguous language", 4, 3, "Business Analyst", "Medium — measurable criteria agreed in discovery"),
    ("Payments without", 3, 5, "Client sponsor + BA", "Medium — gateway/refund/reconciliation confirmed pre-build"),
    ("Health data", 3, 5, "Client sponsor + BA", "Medium — consent/access/retention designed in"),
    ("Personal data", 3, 4, "Client sponsor + BA", "Low-Medium — minimisation + deletion policy agreed"),
    ("Two mobile platforms", 4, 3, "PM + Development team", "Low — approach decided in discovery"),
    ("Advanced feature in v1", 4, 3, "PM", "Low-Medium — phased to v2 unless it is the product"),
    ("No success metrics", 4, 3, "Client sponsor + BA", "Low — 2–3 launch KPIs agreed in proposal"),
    ("timeline is shorter", 4, 4, "PM + Client sponsor", "Medium — phased scope / team / date renegotiated"),
]


def enrich_risk_scoring(risks: list) -> list:
    """Add probability x impact exposure, owner and residual risk to each
    existing risk. Counts, titles and severities are unchanged."""
    for r in risks:
        prob, impact, owner, residual = 3, 3, "Business Analyst", "Medium"
        for key, p, i, o, resi in _RISK_SCORING:
            if key.lower() in r["risk"].lower():
                prob, impact, owner, residual = p, i, o, resi
                break
        r["probability"] = prob
        r["impact_score"] = impact
        r["exposure"] = prob * impact
        r["owner"] = owner
        r["residual_risk"] = residual
    return risks


def build_evidence_register(res: dict, meta: dict) -> list:
    """Every key claim labelled verified / client-provided / assumption /
    hypothesis / recommendation / needs-validation, with source + confidence.
    This is the anti-invention ledger for the whole analysis."""
    rows = [
        {"claim": f"Brief coverage: {res['completeness_detail']['coverage_label']}; "
                  f"verdict: {res['completeness_detail']['estimability_verdict']}",
         "label": "inferred", "source": res["completeness_detail"]["detection_disclosure"],
         "confidence": "Pattern detection only — human confirmation required"},
        {"claim": f"Industry is {res['industry']}",
         "label": "assumption" if (meta.get("industry") in (None, "Auto")) else "client-provided",
         "source": "Keyword pattern match on the brief (override in the sidebar if wrong)"
                   if (meta.get("industry") in (None, "Auto")) else "Set by the user in the sidebar",
         "confidence": "Medium"},
        {"claim": f"{len(res['features'])} features detected with MoSCoW priorities",
         "label": "client-provided", "source": "Each feature quotes the brief wording that triggered it",
         "confidence": "High for presence; Medium for MoSCoW (catalogue default)"},
        {"claim": f"Effort range P50 {res['estimate']['p50_days']} / P80 {res['estimate']['p80_days']} person-days; "
                  f"internal cost range {meta.get('currency', 'BDT')} {res['estimate']['cost']['p50_cost']:,}–"
                  f"{res['estimate']['cost']['p80_cost']:,}",
         "label": "assumption", "source": res["estimate"]["method"],
         "confidence": "Uncalibrated — firms up after discovery; not a quote"},
        {"claim": "Customer segments and draft personas",
         "label": "hypothesis", "source": "Generated from detected roles/industry; validate with 5–8 interviews",
         "confidence": "Low until validated"},
        {"claim": "Competitor categories and research tasks",
         "label": "recommendation", "source": "Categories only — no competitor names, market sizes or prices are asserted",
         "confidence": "High that research is needed; facts pending research"},
        {"claim": f"Recommended approach: {res['recommendation']}",
         "label": "recommendation", "source": "Detected platforms/features; trade-offs listed for client decision",
         "confidence": "Medium"},
        {"claim": "Draft SWOT",
         "label": "hypothesis", "source": "Derived from brief gaps/features; rewrite after competitor research",
         "confidence": "Low until validated"},
    ]
    for m in res["missing"]:
        rows.append({"claim": f"Missing detail: {m['element']}", "label": "needs-validation",
                     "source": m["question_to_ask"], "confidence": "High that it is absent from the brief"})
    for r in res["risks"]:
        rows.append({"claim": f"Risk: {r['risk']}", "label": "needs-validation",
                     "source": r["evidence"], "confidence": f"Exposure {r.get('exposure', '—')}/25 "
                     f"(probability {r.get('probability', '—')} x impact {r.get('impact_score', '—')})"})
    return rows


def build_readiness(res: dict, trace: dict, pert: dict, stakeholders: dict) -> dict:
    """Readiness dashboard indicators alongside (never replacing) the
    completeness score: completeness is not readiness."""
    critical_q = sum(1 for m in res["missing"] if m["severity"] == "High")
    high_risks = sum(1 for r in res["risks"] if r.get("exposure", 0) >= 15 or r["severity"] == "High")
    approvals = sum(1 for d in stakeholders["decision_log"] if "pending" in d["status"] or d["status"].startswith("Open"))
    indicators = [
        {"indicator": "Brief coverage + estimability",
         "value": res["completeness_detail"]["estimability_verdict"],
         "detail": res["completeness_detail"]["coverage_label"] + ". "
                   + res["completeness_detail"]["verdict_reason"]},
        {"indicator": "Critical unanswered questions", "value": str(critical_q),
         "detail": "High-severity missing details that must close in discovery"},
        {"indicator": "Requirement validation coverage", "value": f"{trace['validation_coverage_pct']}%",
         "detail": "Functional requirements traced to acceptance criteria + UAT test cases"},
        {"indicator": "Traceability gaps flagged", "value": str(trace["counts"]["gaps"]),
         "detail": "See Traceability tab (no AC / no test / no objective)"},
        {"indicator": "Estimate confidence", "value": pert["confidence"],
         "detail": "Three-point spread driven by linked open questions + flags; "
                   f"P50 {res['estimate']['p50_days']} / P80 {res['estimate']['p80_days']} person-days"},
        {"indicator": "High-impact risks", "value": str(high_risks),
         "detail": "Exposure >= 15/25 or High severity (probability x impact)"},
        {"indicator": "Outstanding approvals / open decisions", "value": str(approvals),
         "detail": "Decision log entries awaiting client approval or discovery answers"},
    ]
    verdict = res["completeness_detail"]["estimability_verdict"]
    if verdict == "Estimable" and critical_q == 0 and high_risks == 0:
        label = "Ready to scope in detail — short discovery, then a reviewed Scope & Approach document"
    elif verdict != "Not estimable":
        label = "Conditionally ready — Scope & Approach (Draft) can be written, but discovery must close the critical questions before build or any fixed price"
    else:
        label = "Not ready to build — discovery first; do not quote a fixed price on this brief"
    return {"indicators": indicators, "label": label,
            "critical_questions": critical_q, "high_impact_risks": high_risks,
            "outstanding_approvals": approvals}


# --------------------------------------------------------------------------
# 4. PROPOSAL + HANDOVER PACK
# --------------------------------------------------------------------------
def build_proposal_md(res: dict, meta: dict, brief_excerpt: str = "") -> str:
    """Scope & Approach (Draft) rendered from the ProjectModel. Renamed from
    'proposal': commercial pricing/terms belong to a human (and, in the
    portfolio, to the Client Intelligence layer), not to this engine."""
    model = res.get("project_model") or build_project_model(res, meta, brief_excerpt)
    est = model["estimate"]
    cur = est["cost"]["currency"]
    detail = model["completeness"]
    feats = model["features"]
    feat_lines = "\n".join(
        f"- **{r['feature']}** ({r['category']}, {r['moscow']}) — {r['dev_days']} dev-days "
        f"(benchmark, assumed; feature stated in brief)"
        for r in feats) if feats else "- (No features detected — discovery workshop required)"
    waterfall_lines = "\n".join(
        f"| {w['line']} | {w['days']} |" for w in est["waterfall"])
    gap_lines = "\n".join(
        f"- **{g['id']} {g['element']}** ({g['status']}, priority {g['priority']}, owner: {g['owner_role']}): "
        f"{g['question']} Default until answered: {g['default_assumption']}"
        for g in model["elicitation_register"]) or "- None — all standard elements are specified."
    risk_lines = "\n".join(
        f"- **{r['risk']}** ({r['severity']}) — {r['mitigation']}"
        for r in model["risks"]) or "- No structural risks detected."
    phase_lines = "\n".join(
        f"- {ph['phase']}: ~{ph['days']} person-days (~{ph['weeks']} weeks at the stated team/focus)"
        for ph in est["phases"])
    out_lines = "\n".join(f"- {o['item']} — {o['reason']}" for o in model["scope"]["out_of_scope"])
    invalidate = "\n".join(
        f"- {a['statement']}" for a in model["acd_log"]["assumptions"][:6])
    dur = est["duration"]
    return f"""# Scope & Approach (Draft) — {meta.get('client_name', 'Client project')}

> **DRAFT — NOT REVIEWED, NOT APPROVED, NOT A QUOTE.** Generated by ScopeIQ from the client brief.
> Numbers are an uncalibrated P50-P80 internal estimate range, not prices or delivery-date commitments.
> Commercial terms, pricing and sign-off require human decision. Artefact status: Draft.

## 1. Our understanding
Industry detected: **{model['industry']}** (inferred from brief wording — confirm).
Brief coverage: **{detail['coverage_label']}**. Estimability verdict: **{detail['estimability_verdict']}** — {detail['verdict_reason']}
{detail['detection_disclosure']}
User roles identified: {', '.join(model['roles'])}.

## 2. Proposed approach
{res['recommendation']}
Layers: {'; '.join(l['layer'] + ': ' + l['plan'] for l in res['layers'])}

## 3. Feature scope (v1)
{feat_lines}

## 4. Explicitly out of scope
{out_lines}
{model['scope']['note']}

## 5. Estimate — waterfall and range (uncalibrated)
| Line | Person-days |
|---|---|
{waterfall_lines}

**Effort range: P50 {est['p50_days']} to P80 {est['p80_days']} person-days.**
**Internal cost range: {cur} {est['cost']['p50_cost']:,} to {cur} {est['cost']['p80_cost']:,}** at the user-supplied rate of {cur} {est['cost']['day_rate']:g} per person-day. {est['cost']['rate_basis']}
**Duration (capacity-feasibility only):** {dur['formula']} with team size {dur['team_size']} and focus factor {dur['focus_factor']}. P50 {dur['p50']['weeks_computed']} weeks computed ({dur['p50']['weeks_rounded_up_half']} rounded up to the nearest half week); P80 {dur['p80']['weeks_computed']} weeks computed ({dur['p80']['weeks_rounded_up_half']} rounded up). {dur['label']}
Contingency basis: {est['contingency_basis']} Management reserve: not included — {est['management_reserve_note']}
{phase_lines}

## 6. Open questions (elicitation register — close before fixing scope/price)
{gap_lines}

## 7. Risks flagged early
{risk_lines}

## 8. Assumptions that would invalidate this estimate if wrong
{invalidate}

## 9. Next steps
1. Discovery session to close the elicitation register above.
2. Human review of this draft; confirm scope in/out and the estimate basis in writing.
3. Only then: commercial proposal/pricing by an authorised human.
"""


def build_handover_pack(res: dict, meta: dict, brief_text: str) -> bytes:
    """The requirements handover ZIP: clear, complete requirements a delivery
    team can build from without re-asking the client."""
    cur = meta.get("currency", "BDT")
    est = res["estimate"]
    brd = f"""# Business Requirements Document — {meta.get('client_name', 'Client project')}
Generated by ScopeIQ from the client brief. Coverage: {res['completeness_detail']['coverage_label']}; verdict: {res['completeness_detail']['estimability_verdict']}. Status: Draft.

## Business context
- Industry: {res['industry']}
- Roles: {', '.join(res['roles'])}

## Functional requirements (detected features)
{chr(10).join(f"- FR-{i+1:02d} **{r['feature']}** [{r['moscow']}] ({r['category']}) — evidence: {r['evidence']}" for i, (_, r) in enumerate(res['features'].iterrows()))}

## In scope
{chr(10).join('- ' + s for s in res['in_scope'])}
## Out of scope
{chr(10).join('- ' + s for s in res['out_scope'])}
## Assumptions
{chr(10).join('- ' + a for a in res['assumptions'])}
## Open questions (must be answered before build)
{chr(10).join(f"- {m['element']}: {m['question_to_ask']}" for m in res['missing'])}
## Risk register
{chr(10).join(f"- [{r['severity']}] {r['risk']} — Mitigation: {r['mitigation']}" for r in res['risks'])}
## Core data entities (draft)
{', '.join(res.get('entities', [])) or 'To be defined in discovery.'}
## Non-functional requirements
{chr(10).join(f"- **{n['area']}:** {n['requirement']}" for n in res.get('nfrs', []))}
"""
    research_md = f"""# Business & Market Research Scaffold — {res['industry']}
*Scaffold generated from the brief. Market facts must come from the research tasks — never from assumption.*

## Customer segments (hypotheses)
{chr(10).join(f"- **{s['segment']}** — {s['status']}. Key questions: {s['key_questions']}" for s in res['segments'])}
## Draft personas
{chr(10).join(f"- **{p['persona']}** — {p['profile']}. Goal: {p['main_goal']}. Pains: {p['pain_points']}" for p in res['personas'])}
## Competitor categories to research
{chr(10).join('- ' + c for c in res['competitor_categories'])}
## Draft SWOT
{chr(10).join(f"**{k}**" + chr(10) + chr(10).join('- ' + i for i in v) for k, v in res['swot'].items())}
## Research tasks
{chr(10).join(f"{i+1}. {t}" for i, t in enumerate(res['research_tasks']))}
"""
    flows_md = "# User Flows\n" + "".join(
        f"\n## {fl['name']}\n" + " → ".join(fl["steps"]) + f"\n\n```mermaid\n{fl['mermaid']}\n```\n" for fl in res["flows"])
    acceptance_md = "# Acceptance Criteria & User Stories\n*Per detected feature — the sign-off checklist for UAT.*\n" + "".join(
        f"\n## {r['feature']} [{r['moscow']}]\n"
        + "".join(f"- Story: {s}\n" for s in str(r.get('user_stories', '')).split(' | ') if s)
        + "".join(f"- [ ] {a}\n" for a in str(r.get('acceptance_criteria', '')).split(' | ') if a)
        + (f"- Depends on: {r['depends_on']}\n" if str(r.get('depends_on', '')) else "")
        for _, r in res["features"].iterrows()) if len(res["features"]) else "# Acceptance Criteria & User Stories\n\nNo features detected."
    pack = res.get("industry_pack", {})
    industry_md = f"""# Industry Pack — {res['industry']}
*What an experienced BA adds for this industry: features clients forget, the compliance checklist, and typical integrations. Suggested features are NOT in the estimate until confirmed.*

## Suggested additional features
{chr(10).join(f"- **{f[0]}** (~{f[1]} dev-days) — {f[2]}" for f in pack.get('features', []))}
## Compliance & quality checklist
{chr(10).join(f"- [ ] {c}" for c in pack.get('compliance', []))}
## Typical integrations
{chr(10).join('- ' + i for i in pack.get('integrations', []))}
## Non-functional requirements
{chr(10).join(f"- **{n['area']}:** {n['requirement']} — {n['why']}" for n in res.get('nfrs', []))}
## Core data entities (draft)
{', '.join(res.get('entities', []))}
"""
    est_rows = [{"item": w["line"], "days": w["days"], "basis": w["basis"]}
                for w in est["waterfall"]] + [
                {"item": "P50 total (person-days)", "days": est["p50_days"], "basis": est["method"]},
                {"item": f"Internal cost P50 ({cur})", "days": est["cost"]["p50_cost"], "basis": est["cost"]["rate_basis"]},
                {"item": f"Internal cost P80 ({cur})", "days": est["cost"]["p80_cost"], "basis": est["cost"]["label"]},
                {"item": "Duration P80 weeks computed", "days": est["duration"]["p80"]["weeks_computed"],
                 "basis": est["duration"]["formula"] + "; " + est["duration"]["label"]}]
    # ---- v2.1 artifacts (files 11-15; files 01-10 above are unchanged) ----
    trace = res.get("traceability", {"objectives": [], "business_requirements": [], "rows": [], "gaps": [], "counts": {}})
    trace_md = "# Requirements Traceability Matrix\n*Objective → Business Requirement → Functional/Non-functional Requirement → User Story → Acceptance Criteria (Given/When/Then) → UAT Test Case.*\n"
    trace_md += "\n## Objectives\n" + "".join(
        f"- **{o['id']}** {o['objective']} [{o['source']}]" + (f" — evidence: {o['evidence']}" if o["evidence"] else "") + "\n"
        for o in trace["objectives"])
    trace_md += "\n## Business requirements\n" + "".join(
        f"- **{b['id']}** ({b['objective_id']}) {b['requirement']} — {b['status']}\n"
        for b in trace["business_requirements"])
    trace_md += "\n## Matrix\n| Objective | BR | Requirement | Type | MoSCoW | User story | AC | Test cases | Status |\n|---|---|---|---|---|---|---|---|---|\n"
    for row in trace["rows"]:
        story = str(row["user_story"]).replace("|", "/")[:110]
        trace_md += (f"| {row['objective_id']} | {row['br_id']} | {row['requirement_id']} {row['requirement']} "
                     f"| {row['type']} | {row['moscow']} | {story} | {row['ac_ids']} | {row['tc_ids']} | {row['status']} |\n")
    trace_md += "\n## Acceptance criteria (Given/When/Then) and UAT test cases\n"
    for row in trace["rows"]:
        trace_md += f"\n### {row['requirement_id']} {row['requirement']}\n"
        for g in row["gwt_acceptance"]:
            trace_md += f"- {g}\n"
        for tc in row["test_cases"]:
            trace_md += (f"- **{tc['id']}** {tc['scenario']} | Steps: {tc['steps']} "
                         f"| Expected: {tc['expected_result']} | Status: {tc['status']}\n")
    trace_md += "\n## Traceability gaps\n" + (
        "".join(f"- **{g['gap']}** — {g['item']}\n" for g in trace["gaps"]) or "- None flagged.\n")
    trace_md += f"\nValidation coverage: {trace.get('validation_coverage_pct', 0)}% of functional requirements traced to AC + test cases.\n"

    pm = res.get("process_model", {})
    process_md = f"""# AS-IS vs TO-BE Process Model
{pm.get('note', '')}

## Actors
{chr(10).join('- ' + a for a in pm.get('actors', []))}
## AS-IS pain points (draft personas) and bottlenecks (brief evidence)
{chr(10).join('- Pain: ' + p for p in pm.get('pain_points', []))}
{chr(10).join(f"- Bottleneck: {b['bottleneck']} — evidence: {b['evidence']}" for b in pm.get('bottlenecks', [])) or '- No manual-process bottleneck evidenced in the brief — map the current process in discovery.'}
## AS-IS steps
{chr(10).join(f"{i+1}. {s}" for i, s in enumerate(pm.get('as_is_steps', [])))}
```mermaid
{pm.get('as_is_mermaid', '')}
```
```
{pm.get('as_is_bpmn', '')}
```
## TO-BE steps (generated primary flow)
{chr(10).join(f"{i+1}. {s}" for i, s in enumerate(pm.get('to_be_steps', [])))}
```mermaid
{pm.get('to_be_mermaid', '')}
```
```
{pm.get('to_be_bpmn', '')}
```
## Improvement table (illustrative — baseline in discovery)
| Measure | AS-IS | TO-BE | Direction |
|---|---|---|---|
{chr(10).join(f"| {r['measure']} | {r['as_is']} | {r['to_be']} | {r['direction']} |" for r in pm.get('improvement', []))}
"""

    sh = res.get("stakeholders", {"register": [], "raci": [], "decision_log": []})
    stakeholders_md = "# Stakeholders, RACI, Decisions & Change Control\n\n## Stakeholder register\n"
    stakeholders_md += "| Stakeholder | Interest | Influence | Engagement | Source |\n|---|---|---|---|---|\n" + "".join(
        f"| {s['stakeholder']} | {s['interest']} | {s['influence']} | {s['engagement']} | {s['source']} |\n"
        for s in sh["register"])
    stakeholders_md += "\n## RACI\n| Activity | Responsible | Accountable | Consulted | Informed |\n|---|---|---|---|---|\n" + "".join(
        f"| {r['activity']} | {r['responsible']} | {r['accountable']} | {r['consulted']} | {r['informed']} |\n"
        for r in sh["raci"])
    stakeholders_md += "\n## Decision log\n" + "".join(
        f"- **{d['id']}** {d['decision']} — Basis: {d['basis']} — Status: {d['status']}\n"
        for d in sh["decision_log"])
    stakeholders_md += ("\n## Change-request register (pre-computed impact templates)\n"
                        "*Each row prices one scope change before it is requested. A real change request "
                        "needs client-sponsor approval; after approval, re-run traceability and UAT cases.*\n"
                        "| ID | Change | Dev-days delta | Effort delta (person-days) | Cost delta | Duration delta (weeks) | AC affected | Dependent features |\n"
                        "|---|---|---|---|---|---|---|---|\n") + "".join(
        f"| {c['id']} | {c['change']} | {c['dev_days_delta']:+g} | {c['effort_delta_days']:+g} | "
        f"{cur} {c['cost_delta']:+,} | {c['duration_delta_weeks']:+g} | {c['affected_acceptance_criteria']} | "
        f"{c['dependent_features']} |\n" for c in res.get("change_register", []))

    evidence_md = "# Evidence Register & Risk Scoring\n*Every key claim labelled: verified / client-provided / assumption / hypothesis / recommendation / needs-validation.*\n\n"
    evidence_md += "| Claim | Label | Source | Confidence |\n|---|---|---|---|\n" + "".join(
        f"| {e['claim']} | {e['label']} | {e['source']} | {e['confidence']} |\n"
        for e in res.get("evidence_register", []))
    evidence_md += "\n## Risk scoring (probability x impact)\n| Risk | Severity | Probability (1-5) | Impact (1-5) | Exposure (/25) | Owner | Mitigation | Residual risk |\n|---|---|---|---|---|---|---|---|\n" + "".join(
        f"| {r['risk']} | {r['severity']} | {r.get('probability', '—')} | {r.get('impact_score', '—')} | "
        f"{r.get('exposure', '—')} | {r.get('owner', '—')} | {r['mitigation']} | {r.get('residual_risk', '—')} |\n"
        for r in res["risks"])

    pert = res.get("pert", {"rows": [], "estimate": est, "assumptions": []})
    pert_md = f"""# Three-Point Estimate, Monte Carlo Range & Assumptions Register
*One estimate: per-feature O/M/P (spread driven by linked open questions + flags), seeded Beta-PERT Monte Carlo, named overhead waterfall, derived contingency. Uncalibrated — a range, not a quote. Status: Draft.*

| Feature | MoSCoW | Optimistic | Most likely | Pessimistic | Expected | Uncertainty | Linked open questions | Flags |
|---|---|---|---|---|---|---|---|---|
{chr(10).join(f"| {r['feature']} | {r['moscow']} | {r['optimistic']} | {r['most_likely']} | {r['pessimistic']} | {r['pert_expected']} | {r['uncertainty_class']} | {r['linked_open_questions']} | {r['flags']} |" for r in pert['rows'])}
- Expected development effort: **{pert.get('dev_expected_days', '—')} person-days**
- Effort range: **P50 {est['p50_days']} / P80 {est['p80_days']} person-days** (Monte Carlo {est['monte_carlo']['draws']} draws, seed {est['monte_carlo']['seed']})
- Internal cost range: **{cur} {est['cost']['p50_cost']:,} – {cur} {est['cost']['p80_cost']:,}**. {est['cost']['rate_basis']}
- Contingency: **{est['contingency_days']} days derived** (spread {est['contingency_spread_days']} + discrete-risk EMV {est['contingency_discrete_emv_days']}). Management reserve not included.
- Correlation bounds: independent P80 {est['correlation_bounds']['independent_p80_days']} days; fully-correlated P80 {est['correlation_bounds']['fully_correlated_p80_days']} days. {est['correlation_bounds']['basis']}
- Duration: {est['duration']['formula']}; P80 {est['duration']['p80']['weeks_computed']} weeks computed ({est['duration']['p80']['weeks_rounded_up_half']} rounded up). {est['duration']['label']}
- Dependency critical-path proxy: {pert.get('critical_path_dev_days', '—')} dev-days (longest depends_on chain; not a schedule).

## Assumptions register
{chr(10).join('- ' + a for a in pert['assumptions'])}
"""
    graph = res.get("traceability_graph") or build_graph(res)
    health = res.get("traceability_health") or validate_graph(graph)["health"]
    validation = res.get("traceability_validation") or validate_graph(graph)
    brief_hash = hashlib.sha256((brief_text or "").encode("utf-8")).hexdigest()
    health_md = ("# Traceability health (always shown — gaps never hidden)\n"
                 f"- Counts: objectives={health['counts']['objectives']}, BR={health['counts']['br']}, "
                 f"FR={health['counts']['fr']}, NFR={health['counts']['nfr']}, "
                 f"AC={health['counts']['ac']}, TC={health['counts']['tc']}\n"
                 f"- FR coverage: {health['fr_coverage_pct']}% | AC-to-TC coverage: {health['ac_tc_coverage_pct']}%\n"
                 f"- Orphans: {health['orphan_count']} | Untestable AC candidates: {health['untestable_ac_count']} | "
                 f"Unmeasurable NFRs: {health['unmeasurable_nfr_count']} | "
                 f"Must FRs without negative AC: {health['must_fr_no_negative_ac']}\n"
                 f"- Errors: {health['error_count']} | Warnings: {health['warning_count']}\n\n"
                 "## Issues\n" + ("".join(
                     f"- [{i['severity']}] {i['code']} {i['item']}: {i['message']}\n"
                     for i in validation["issues"]) or "- None.\n") +
                 "\nACs are candidates (Draft). Unstated thresholds are <<TBC with client>>, never invented.\n")
    adr_md = "# ADR & Benefits Registers (Draft — TO CONFIRM)\n\n## Architecture decisions\n" + "".join(
        f"- **{a['id']}** {a['decision']} | Context: {a['context']} | Alternatives: {a['alternatives']} | "
        f"Trade-offs: {a['trade_offs']} | Status: {a['status']} | Owner: {a['owner']}\n"
        for a in res.get("adr_register", [])) + "\n## Benefits (baseline unknown, target TBC — no invented %)\n" + "".join(
        f"- **{b['id']}** ({b['objective_id']}) {b['benefit']} | Baseline: {b['baseline']} | "
        f"Target: {b['target']} | Measurement: {b['measurement']} | Owner: {b['owner']} | "
        f"Evidence: {b['evidence_status']}\n" for b in res.get("benefits_register", []))
    def _dc(name, content):
        return document_control(name, brief_hash) + content if name.endswith(".md") else content
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("01_requirements_BRD.md", _dc("01_requirements_BRD.md", brd))
        z.writestr("02_scope_and_approach_draft.md", _dc("02_scope_and_approach_draft.md", build_proposal_md(res, meta, brief_text)))
        z.writestr("03_research_scaffold.md", _dc("03_research_scaffold.md", research_md))
        z.writestr("04_user_flows.md", _dc("04_user_flows.md", flows_md))
        z.writestr("05_features_scope.csv", res["features"].to_csv(index=False))
        z.writestr("06_gaps_and_risks.csv", pd.DataFrame(
            [{"type": "Missing detail", "item": m["element"], "severity": m["severity"], "action": m["question_to_ask"]} for m in res["missing"]] +
            [{"type": "Risk", "item": r["risk"], "severity": r["severity"], "action": r["mitigation"]} for r in res["risks"]]).to_csv(index=False))
        z.writestr("07_estimate.csv", pd.DataFrame(est_rows).to_csv(index=False))
        z.writestr("08_original_brief.txt", brief_text)
        z.writestr("09_acceptance_criteria.md", _dc("09_acceptance_criteria.md", acceptance_md))
        z.writestr("10_industry_pack_and_nfr.md", _dc("10_industry_pack_and_nfr.md", industry_md))
        z.writestr("11_traceability_matrix.md", _dc("11_traceability_matrix.md", trace_md))
        z.writestr("12_asis_tobe_process.md", _dc("12_asis_tobe_process.md", process_md))
        z.writestr("13_stakeholders_raci_change.md", _dc("13_stakeholders_raci_change.md", stakeholders_md))
        z.writestr("14_evidence_and_risk_register.md", _dc("14_evidence_and_risk_register.md", evidence_md))
        z.writestr("15_three_point_estimate_and_assumptions.md", _dc("15_three_point_estimate_and_assumptions.md", pert_md))
        z.writestr("16_adr_and_benefits_registers.md", _dc("16_adr_and_benefits_registers.md", adr_md))
        z.writestr("17_traceability_health.md", _dc("17_traceability_health.md", health_md))
        z.writestr("18_backlog_jira.csv", backlog_jira_csv(graph))
        z.writestr("19_backlog_azure_devops.csv", backlog_azure_csv(graph))
        z.writestr("00_pack_index.md", pack_index_md(brief_hash))
        z.writestr("00_project_model.scopeiq.json",
                   json.dumps(res.get("project_model") or build_project_model(res, meta, brief_text),
                              indent=2, ensure_ascii=False))
    return buf.getvalue()
