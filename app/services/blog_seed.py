"""
Starter blog posts (the use cases on How it works link to them). Added on startup only if a post
with the same slug doesn't exist — so edits made in Admin → Blog are never overwritten.
To retire one, unpublish it in the admin (deleting it would let it be re-added on the next deploy).
"""
from __future__ import annotations

import logging
from datetime import datetime

logger = logging.getLogger("bondrova.blog_seed")

AUTHOR = "Bondrova Team"
CATEGORY = "Use cases"
# Free CC0 (public-domain) photos from Wikimedia Commons / rawpixel, served by the frontend.
COVER_BASE = "https://bondrova.com/images/blog"

POSTS = [
    {
        "slug": "buy-and-sell-high-value-items-online-safely-with-escrow",
        "title": "How to Buy and Sell High-Value Items Online Safely with Escrow",
        "excerpt": "Phones, laptops, cars, collectibles: when the price is high and you don't know the other person, escrow lets the buyer inspect before paying and the seller ship knowing the money is there.",
        "content": """Buying a used iPhone from someone on Instagram, a car from a dealer in another city, or a rare collectible from a stranger online always comes down to one question: who goes first? If the buyer pays first, they risk never seeing the item. If the seller ships first, they risk never seeing the money. Escrow removes that question.

## What escrow does in a marketplace deal

With Bondrova, the buyer pays into escrow instead of paying the seller directly. The money is held by Bondrova, not by either party. The seller can see that the payment is secured before they ship or hand over the item. The buyer gets the item, checks it, and only then is the money released to the seller.

Bondrova is an escrow service, not a payment gateway. Card and bank payments are processed by licensed payment providers; our job is to hold the deal money safely and release it only when the buyer is satisfied.

## Step by step

1. Create the deal: describe the item (model, condition, serial number, what's included) and agree the price.
2. The other party accepts, and you both sign the agreement Bondrova generates from those terms.
3. The buyer pays into escrow. The seller sees the payment is secured.
4. The seller ships or meets the buyer and hands over the item.
5. The buyer inspects it. If it's as described, they approve and the money is released to the seller.

## Handover codes for in-person deals

Meeting in person to swap a phone or a laptop? The buyer can create a one-time handover code in the app and give it to the seller only once they have the item in hand and have checked it. The seller enters the code, which confirms the handover and releases the payment straight away. No waiting, and no "I'll send it when I get home".

## Know who you're dealing with

Before you accept or fund a deal, you see the other person's Trust Score (300 to 850, like a credit score), their star rating from previous deals and whether their identity is verified. A new member isn't a red flag, but with less history it's sensible to be specific about the item's condition in the deal description.

## If something goes wrong

If the item isn't what was described, the buyer raises a dispute before approving. The money stays in escrow while Bondrova reviews both sides' evidence (photos, messages, delivery proof) and decides where it goes.

## Proof for both sides

Every deal has a receipt showing what was paid into escrow, what was released and what's still held, with a verification code and QR code. Anyone can check it at bondrova.com/verify, so a fake payment screenshot is easy to spot.

## Tips for high-value items

• Put the details in the deal: model, storage, condition, accessories, IMEI or VIN.
• For vehicles and expensive electronics, agree how long the buyer has to inspect.
• Keep all messages about the deal on Bondrova, so they can be used as evidence if needed.
• Never release payment before you've checked the item.

Ready to buy or sell safely? Create a free account and start your first protected deal.""",
    },
    {
        "slug": "milestone-payments-for-freelance-projects",
        "title": "Milestone Payments for Freelance Projects: Get Paid for Every Stage",
        "excerpt": "Break a project into milestones, fund each one into escrow before work starts, and release payment as each deliverable is approved. Security for freelancers and clients alike.",
        "content": """Freelancers get ghosted after delivering. Clients pay a big deposit and never hear back. Both problems have the same cause: one side has to trust the other with money before the work is done. Milestone payments held in escrow fix that for both sides.

## What is a milestone payment?

A milestone is one stage of a project with its own deliverable, price and due date. For a website it might be design, development and launch. For a logo, it might be concepts, revisions and final files. Instead of paying everything up front or everything at the end, the client pays for one stage at a time.

## How it works on Bondrova

1. The freelancer or client creates the deal and splits it into milestones, each with an amount, due date and what counts as "done".
2. The other side accepts, and both sign the agreement Bondrova generates from the deal's terms.
3. The client pays the first milestone into escrow. Work on a milestone only starts once it is fully funded, so the freelancer never works on unpaid stages.
4. The freelancer delivers and uploads the files or proof.
5. The client approves, asks for changes, or raises a dispute. On approval, that milestone's money is released to the freelancer.
6. Repeat for the next milestone until the project is done.

## For freelancers and agencies

• The money for each stage is in escrow before you start it.
• If the client goes quiet after you deliver, the milestone is released automatically after the review period. You're not left chasing an invoice.
• If the next milestone isn't funded yet, the deal pauses instead of you working ahead for free. A milestone already in progress is never paused.
• Every completed deal builds your Trust Score, and you can share your public track record with new clients.
• Every payment shows on the deal's receipt, with a verification code anyone can check.

## For clients

• You pay for one stage at a time and nothing is released before you approve it.
• You can pay all milestones up front if you prefer; each one is still released separately.
• You can ask for revisions on a delivery, or raise a dispute if the work isn't what was agreed.
• You see the freelancer's Trust Score, reviews and verification before you hire them.

## Writing good milestones

• Make each milestone a clear deliverable: "homepage design, desktop and mobile, 2 rounds of revisions" beats "design".
• Keep the first milestone smaller when you're working together for the first time.
• Agree due dates you can actually meet. On-time delivery counts towards the Trust Score.

## Rate each other

After each milestone and at the end of the project, both sides rate each other. Good ratings raise your Trust Score, which helps you win the next client or find the next reliable freelancer.

Start your next project with milestone payments: create a free Bondrova account and set up the deal in minutes.""",
    },
    {
        "slug": "escrow-for-international-trade",
        "title": "Escrow for International Trade: Pay Across Borders Without the Risk",
        "excerpt": "Importing goods or working with a supplier abroad? Escrow makes sure goods are delivered before payment is released, with milestone payments for production, shipping and delivery.",
        "content": """Doing business across borders means dealing with people you may never meet, in another currency, under another country's rules. A supplier who wants full payment before shipping and a buyer who wants the goods before paying can both be right, and that standoff kills a lot of good deals. Escrow lets the deal go ahead.

## How escrow protects cross-border deals

The buyer pays into Bondrova escrow. The supplier sees the payment is secured before producing or shipping. The money is released only when the agreed goods are delivered and approved, or stage by stage with milestone payments.

## Use milestones for longer trades

International orders often happen in steps. Split the deal to match:

• Milestone 1: production or sourcing, released when the supplier shows the goods are ready (photos, inspection report).
• Milestone 2: shipping, released when the goods are shipped (bill of lading, tracking).
• Milestone 3: delivery, released when the buyer receives and checks the goods.

Each milestone is paid into escrow before that stage starts and released separately when it's approved, so neither side carries the whole risk at once.

## Currencies

Agree the deal's currency up front: US dollars are common for cross-border trade, but you can price a deal in naira or any currency Bondrova supports. Each side can pay from, and withdraw to, their own currency, converted at Bondrova's published rate, and see every amount in their own currency. Funding and withdrawals go through licensed payment providers; Bondrova is an escrow service, not a payment gateway.

## A written agreement both sides sign

Bondrova generates an escrow agreement from the deal's terms: the parties, what is being delivered, the milestones and prices, due dates and how disputes are handled. Both parties sign it online. If the terms change, a new version is created for both to sign again, so there's never confusion about what was agreed.

## Verified counterparties

Members verify their identity, and every buyer and seller has a Trust Score built from their completed deals, reliability, disputes and reviews. Check it before you commit to a new supplier or buyer.

## If the goods aren't right

If the goods arrive damaged, short or different from what was agreed, the buyer raises a dispute before releasing payment. The money stays in escrow while Bondrova reviews the evidence from both sides and decides where it goes.

## Paperwork you can trust

Every deal has a receipt showing what was paid into escrow, released and refunded, with a verification code and QR code. Your bank, customs agent or business partner can check it at bondrova.com/verify.

## Checklist for an international deal

• Describe the goods exactly: specifications, quantity, packaging, Incoterms if you use them.
• Agree which documents prove each milestone (inspection report, bill of lading, delivery note).
• Set realistic due dates that allow for shipping and customs.
• Keep all communication about the deal on Bondrova.

Trade with confidence across borders: create a free Bondrova account and set up your first protected international deal.""",
    },
    {
        "slug": "escrow-contract-generation-and-e-signature",
        "title": "Escrow Contracts Generated for Every Deal, Signed Online",
        "excerpt": "Bondrova writes the escrow agreement from your deal's terms and both parties sign it online. Change the terms and a new version is created to sign again, so there's never doubt about what was agreed.",
        "content": """Most payment disputes start with "that's not what we agreed". A WhatsApp chat or a phone call is easy to forget, misread or deny. On Bondrova, every deal comes with a written escrow agreement, generated from the deal itself and signed by both parties.

## What goes into the contract

When both parties are on the deal, Bondrova generates the agreement automatically from what you entered:

• The buyer and the seller.
• What is being delivered: the deal title and description.
• Every milestone, with its price, due date and what counts as "done".
• Who pays the escrow fee.
• How payment works: each milestone is paid into escrow before work on it starts, and released when the buyer approves it.
• The review period, after which delivered work that is neither approved nor disputed is released automatically.
• How disputes and cancellations are handled, including the dispute fee.

## Signing it

Each party reads the agreement and signs it by typing their full name exactly as it appears on their verified account. Bondrova records the time of each signature and ties it to the exact terms through a reference code printed on the contract (a fingerprint of the terms). When both have signed, the contract shows "Signed by both parties".

## When the terms change

If anything in the deal changes, such as a milestone's price, title or due date, Bondrova creates a new version of the contract. The old version is marked as superseded, and both parties sign again. Nobody can quietly change the terms after you've signed.

## Check that a contract is genuine

Every contract carries a verification code (BDR-…) and a QR code. Anyone you share it with, such as a bank, lawyer or business partner, can enter the code at bondrova.com/verify to see the version, the deal total and when each party signed, straight from Bondrova's records.

## Download, print or share

Open the contract from the deal page and choose "Download PDF / Print". It's a clean, printable document you can keep with your records.

## Why this matters

• Buyers know exactly what they're paying for at each stage.
• Sellers know exactly what they must deliver to be paid.
• If there is a dispute, Bondrova reviews it against the signed terms, not against memory.

Create a deal on Bondrova and your contract is ready as soon as the other party joins.""",
    },
    {
        "slug": "invoices-paid-into-escrow",
        "title": "Send an Invoice That's Paid into Escrow, Not Your Bank Account",
        "excerpt": "Sellers can send the buyer a branded invoice for what's due on each milestone. The buyer pays it into Bondrova escrow on the deal, so both sides are protected and nobody pays outside the platform.",
        "content": """A normal invoice asks the buyer to trust you: pay first, and hope the work arrives. A Bondrova invoice works differently. It tells the buyer exactly what's due on each milestone, and the buyer pays it into escrow, not into the seller's bank account.

## What the invoice shows

• Your business name and logo (add them in Settings → Receipt branding).
• Who it's billed to.
• Every milestone on the deal, with its price, the buyer's share of the escrow fee, and what's still due.
• Which milestones are already paid into escrow or released.
• The total still due into escrow.
• A verification code and QR code anyone can check at bondrova.com/verify.

## How to send one

1. Open the deal and go to "Contract, invoice & receipt".
2. Click "Send to buyer". The buyer gets the invoice by email and a notification in the app.
3. The buyer pays it on the deal page in Bondrova. The money goes into escrow, and you can see it there before you start the milestone.

You can also view, download or print the invoice, or email a copy to yourself.

## Why the buyer never pays you directly

Every Bondrova invoice says it plainly: pay into Bondrova escrow, never directly to the seller. Money paid outside Bondrova isn't protected, for the buyer or for you. Paid into escrow, the buyer knows they won't lose it if the work isn't delivered, and you know the money is real before you start.

## Always up to date

The invoice is worked out from the deal at the moment you open it. When the buyer pays a milestone, the next invoice shows less due. Older invoices still verify as genuine, but the verification page marks them "out of date" and points to the newer one, so nobody can wave an old invoice around.

## When there's nothing to invoice

If every open milestone is already paid into escrow, the invoice says "Nothing is due" and you can't send it to the buyer. There's no invoice for a cancelled deal.

Set up your business logo in Settings, then send your first escrow invoice from any deal.""",
    },
    {
        "slug": "verifiable-receipts-and-proof-of-payment",
        "title": "Receipts and Proof of Payment You Can Actually Verify",
        "excerpt": "Every Bondrova deal has a receipt showing what was paid into escrow, released, refunded and still held, with a verification code and QR code. Fake payment screenshots stop working.",
        "content": """"I've sent the money, check your account" followed by a doctored screenshot is one of the oldest tricks in online trade. Bondrova receipts are built so that can't work.

## What a Bondrova receipt shows

• The deal, the buyer and the seller.
• Every milestone and whether it's released.
• Every payment: paid into escrow, released to the seller, refunded to the buyer.
• Bondrova's fees.
• How much is still held in escrow.

If money is still in escrow, the receipt says so in plain words: it has not been paid to the seller yet. A receipt never suggests money was released when it's still being held. Until something has been released or refunded, the document is titled "Escrow statement" rather than "Payment receipt".

## Verify any receipt in seconds

Every receipt carries a code like BDR-2026-XXXXXXXX and a QR code. Scan it, or enter the code at bondrova.com/verify, and you'll see the figures Bondrova has on record for that document. If the figures on the receipt you were shown don't match, it has been altered.

If more money has moved since the receipt was issued, the verification page says the receipt is genuine but out of date, and links to the newer one.

## Branded receipts

Businesses can add their name and logo and choose a receipt style (Classic, Modern or Minimal) in Settings. The receipt shows the buyer's branding, so a company paying a supplier gets receipts that fit its own records.

## Emailed automatically

When a deal completes, or is cancelled and money goes back to the buyer, both parties are emailed the final receipt. You can also open, download, print or email the receipt any time from the deal page, and see amounts in your own currency with the deal's official figure beside them.

## Useful for

• Your accounts and bookkeeping.
• Showing a business partner, bank or customs agent that a payment really happened.
• Settling "did you pay or not?" in seconds.

Every deal on Bondrova comes with a receipt. Start a deal and you'll have proof of every payment.""",
    },
    {
        "slug": "handover-codes-for-in-person-deals",
        "title": "Handover Codes: Release Payment the Moment You Receive the Goods",
        "excerpt": "Meeting in person to exchange a phone, laptop or car part? The buyer gives the seller a one-time code only after checking the item, and entering it releases the payment instantly.",
        "content": """Escrow is perfect for online deals, but many trades end face to face: you meet the seller, check the phone, and want to pay right there. Handover codes make that safe.

## How a handover code works

1. The deal is set up and the milestone is fully paid into escrow, as usual.
2. When you're ready to meet, the buyer opens the milestone in Bondrova and creates a one-time 6-digit handover code.
3. The buyer checks the item. Only when they're happy do they tell the seller the code.
4. The seller enters the code in Bondrova. That confirms the handover and releases the milestone's payment to the seller immediately.

No waiting for the buyer to get home and click "approve", and no "I'll send it later".

## Safe for both sides

• The seller can see the money is in escrow before the meeting.
• The buyer gives the code only after checking the item, and the code is the buyer's consent to release.
• The code works once, expires after 14 days, and is locked after 5 wrong tries, so it can't be guessed. The buyer can create a new one at any time.
• Only the seller can enter it, and only on that milestone.
• A handover can't be used while there's an open dispute on the milestone, or on a cancelled deal.

## Tips

• Never share the code before you've checked the item. Treat it like cash.
• Check serial numbers, IMEI or VIN against what's written in the deal.
• Meet somewhere public and well lit.

## Not meeting in person?

You don't need a code. The seller marks the milestone delivered, and the buyer approves it in the app, or it's released automatically after the review period if the buyer doesn't respond.

Handover codes are available on every funded milestone. Start a deal and try it on your next in-person trade.""",
    },
    {
        "slug": "courier-delivery-and-tracking-inside-your-escrow-deal",
        "title": "Book a Courier and Track Delivery Inside Your Escrow Deal",
        "excerpt": "Sending goods to the buyer? Book a same-day, next-day, nationwide or international courier from the deal page, track it live, and the milestone is marked delivered the moment the courier drops it off.",
        "content": """Escrow protects the money. But with physical goods, the hard part is often the delivery in between: who books the rider, who pays, and how does the buyer know it's on the way? On Bondrova you can do all of it from the deal itself. It's optional: use your own courier if you prefer.

## How it works

1. Open the deal and go to **Delivery**. Either party can book once the other party has joined the deal.
2. Enter the pickup and delivery addresses and what's being sent (item type, weight, value and size).
3. Bondrova shows live prices from couriers that can take the parcel. Filter by **same day**, **next day** or all options, including nationwide and international.
4. Choose a courier and who pays for delivery: the buyer or the seller. The one paying confirms, and it's paid from their Bondrova wallet.
5. The booking is made and tracking appears on the deal page for both of you, with each step: confirmed, picked up, in transit, delivered.

## Delivered means delivered

When the courier delivers to the buyer, Bondrova marks the milestone as delivered automatically and the buyer's review period starts. The buyer checks the goods and approves, asks for changes or opens a dispute, exactly as with any delivery. No more "I've sent it" with nothing to show.

## Returns too

Something wrong with the item? A return from the buyer back to the seller can be booked the same way and tracked on the same deal.

## About same-day delivery

Same-day riders usually need to be booked early in the day, mostly cover the same city, and don't all run every day (often not on Sundays or public holidays). If there's no same-day option for your route, try an earlier pickup date or pick next-day or standard delivery.

## What it costs

The price you see is the courier's price plus Bondrova's delivery service fee, shown before you pay. Delivery is paid separately from the escrow. If the booking fails, or it's cancelled before the parcel is picked up, the delivery payment goes back to the wallet. Once the parcel has been picked up, delivery fees aren't refundable.

## Why book through the deal

• Both sides see the same tracking, so there's no argument about where the parcel is.
• The delivery record (courier, tracking number, dates) stays on the deal, which helps if there's ever a dispute.
• The seller is paid faster, because the buyer's review period starts as soon as the courier delivers.

Open a deal and look for the Delivery card to book your first courier.""",
    },
    {
        "slug": "trust-score-know-who-you-are-dealing-with",
        "title": "The Bondrova Trust Score: Know Who You're Dealing With",
        "excerpt": "Every buyer and seller has a Trust Score from 300 to 850, like a credit score, built from completed deals, reliability, disputes, reviews and verification. See it before you deal with anyone.",
        "content": """Before you pay a stranger or start work for one, the most useful thing to know is how they've treated everyone else. That's what the Bondrova Trust Score tells you.

## A credit score for deals

Every buyer and seller on Bondrova has a Trust Score between 300 and 850. It's recalculated whenever something happens on their deals, and it's built from five things:

• Deal history (35%): completed deals and the value traded.
• Reliability (30%): for sellers, delivering on time with few revisions; for buyers, funding before the deadline and responding to deliveries.
• Disputes (20%): disputes decided against them pull the score down sharply.
• Reviews (10%): star ratings from people they've dealt with.
• Verification (5%): ID, live face check, BVN, email and time on Bondrova.

## What the levels mean

• Excellent (800–850): one of Bondrova's most reliable members, with a long record, great reviews and no disputes lost.
• Very good (740–799): consistently completes deals on time and gets good reviews.
• Good (670–739): a solid record of completed deals with few problems.
• Fair (580–669): has completed some deals, but with a few problems such as late deliveries, revisions or a lost dispute. Check their reviews.
• Building (below 580): new on Bondrova or few completed deals so far. Not a red flag; there's just less history to go on, so a smaller first milestone is sensible.

## Where you see it

• When you type someone's email to create a deal, you see their score, star rating, completed deals and verification before you send the invitation.
• Invitations show the inviter's Trust Score, so the person you invite knows who's asking.
• On every deal page, next to the other party's name.
• On their public track-record page, if they share it.

## Ratings after every milestone

After each milestone of a multi-milestone deal, and at the end of every deal, both sides rate each other. Every rating feeds the Trust Score, and you're reminded to leave one.

## How to raise your score

• Complete deals, and deliver or pay on time.
• Respond to deliveries promptly.
• Resolve issues with the other party before they become disputes.
• Finish identity verification.

A higher score also unlocks bigger deal limits. Join Bondrova and start building yours.""",
    },
    {
        "slug": "escrow-refund-policy",
        "title": "Bondrova Refund Policy: What Happens to Money in Escrow",
        "excerpt": "Exactly when money held in escrow goes back to the buyer: part-payments on deals not fully funded in time, cancellations both parties agree to, and disputes. Plus what can't be refunded once a milestone is released.",
        "content": """While money is in Bondrova escrow, it belongs to the deal, not to the buyer or the seller, until it's released. This policy explains exactly when it goes back to the buyer, and when it doesn't.

## 1. Before the deal is accepted

Nothing has been paid into escrow yet, so there's nothing to refund. Whoever sent the invitation can withdraw it at any time before it's accepted.

## 2. No milestone is fully paid by the funding deadline

This only matters if the buyer paid part of a milestone: if nothing was paid at all, there is nothing to refund and the deal is simply cancelled. After a deal is accepted, the buyer has a funding deadline. Both parties are reminded 3 days and 1 day before it. If no milestone has been fully paid into escrow by then, both parties are told and the buyer gets a grace period (3 days unless Bondrova sets otherwise), with a final reminder on its last day. If nothing is fully paid by the end of the grace period, the deal is cancelled automatically and any part-payment is returned to the buyer.

## 3. Both parties agree to cancel

Once a deal has started, it can only be cancelled if the other party agrees. Either side sends a cancellation request with a reason, and the other accepts or declines. Both of you can attach photos to the request to show the state of the work or goods. If they accept:

• The buyer can choose to pay the seller part of the escrow, for example for work already done. The buyer can offer it in the request, or the seller can ask for an amount, which the buyer must accept. Bondrova's usual escrow fee applies to that part, as on any release.
• Everything else in escrow for unreleased milestones goes back to the buyer, including the buyer's share of the escrow fee on it.
• Milestones already released stay paid to the seller.
• A verification agent who already completed their check and submitted their report keeps their fee, because the work was done. If they hadn't finished, the fee is refunded to the buyer.
• Only this deal's escrow is touched; money held for the buyer's other deals is not affected.

## 4. A dispute is decided

Either party can raise a dispute before a milestone is released. While the dispute is open, the money stays in escrow. Bondrova reviews both sides' evidence against the signed contract and decides where the escrowed money goes. It can return all or part of it to the buyer, or release it to the seller. A deal under dispute can't be cancelled by agreement; it's settled through the dispute.

The dispute fee (shown before you open a dispute) is paid by whoever raises it and is not refunded.

## 5. After a milestone is released

Released money has been paid to the seller, so it can't be refunded through escrow. That's why the buyer should approve a milestone only after checking the delivery, and raise any problem before approving. Delivered work that's neither approved nor disputed within the review period is released automatically.

## Where refunds go

Refunds are returned to the buyer's Bondrova wallet, usually immediately once the refund is processed. From there they can be used for another deal or withdrawn to a bank account. Withdrawing is currently free. Withdrawals are reviewed before they're paid out, for your security.

## What isn't refundable

• Charges from payment providers for card or bank deposits.
• Dispute fees.
• The escrow fee on milestones that were released.

## Proof of every refund

Every refund appears on the deal's receipt, and both parties are emailed the final receipt when a deal is cancelled with a refund. Each receipt has a verification code anyone can check at bondrova.com/verify.

Questions about a refund? Contact support@bondrova.com with your deal reference.""",
    },
]


# Earlier seeded wording, per slug, as a function of the current text. A post whose content still
# equals the earlier wording (i.e. never edited in the admin) is updated to the current text.
_OLD_DEADLINE = 'After a deal is accepted, the buyer has a funding deadline. If no milestone has been fully paid into escrow by then, the deal is cancelled automatically and any part-payment is returned to the buyer.'
_NEW_DEADLINE = 'After a deal is accepted, the buyer has a funding deadline. Both parties are reminded 3 days and 1 day before it. If no milestone has been fully paid into escrow by then, both parties are told and the buyer gets a grace period (3 days unless Bondrova sets otherwise), with a final reminder on its last day. If nothing is fully paid by the end of the grace period, the deal is cancelled automatically and any part-payment is returned to the buyer.'


_OLD_CANCEL = "Once a deal has started, it can only be cancelled if the other party agrees. Either side sends a cancellation request with a reason, and the other accepts or declines. If they accept:\n\n• Every unreleased milestone's escrow goes back to the buyer, including the buyer's share of the escrow fee on those milestones.\n• Milestones already released stay paid to the seller.\n• Any verification-agent fee still held is refunded to the buyer.\n"
_NEW_CANCEL = "Once a deal has started, it can only be cancelled if the other party agrees. Either side sends a cancellation request with a reason, and the other accepts or declines. Both of you can attach photos to the request to show the state of the work or goods. If they accept:\n\n• The buyer can choose to pay the seller part of the escrow, for example for work already done. The buyer can offer it in the request, or the seller can ask for an amount, which the buyer must accept. Bondrova's usual escrow fee applies to that part, as on any release.\n• Everything else in escrow for unreleased milestones goes back to the buyer, including the buyer's share of the escrow fee on it.\n• Milestones already released stay paid to the seller.\n• A verification agent who already completed their check and submitted their report keeps their fee, because the work was done. If they hadn't finished, the fee is refunded to the buyer.\n"


def _refund_v3(cur: str) -> str:   # before cancellation payments to the seller / agent rule
    return cur.replace(_NEW_CANCEL, _OLD_CANCEL)


def _refund_v2(cur: str) -> str:   # before the grace period was added
    return _refund_v3(cur).replace(_NEW_DEADLINE, _OLD_DEADLINE)


def _refund_v1(cur: str) -> str:   # before withdrawals were free
    return _refund_v2(cur).replace(
        "withdrawn to a bank account. Withdrawing is currently free. Withdrawals are reviewed",
        "withdrawn to a bank account. Withdrawals are reviewed").replace(
        "• Charges from payment providers for card or bank deposits.\n• Dispute fees.",
        "• Charges from payment providers for card or bank deposits.\n• Withdrawal fees.\n• Dispute fees.")


_OLD_FX = 'Deals on Bondrova use US dollars as the base, which keeps the price clear for both sides wherever they are. Each user can view amounts in their own currency, including Nigerian naira. Funding and withdrawals go through licensed payment providers; Bondrova is an escrow service, not a payment gateway.'
_NEW_FX = "Agree the deal's currency up front: US dollars are common for cross-border trade, but you can price a deal in naira or any currency Bondrova supports. Each side can pay from, and withdraw to, their own currency, converted at Bondrova's published rate, and see every amount in their own currency. Funding and withdrawals go through licensed payment providers; Bondrova is an escrow service, not a payment gateway."

_OLD_FUNDING_H = "## 2. The deal isn't funded by the funding deadline\n\nAfter a deal is accepted, the buyer has a funding deadline."
_NEW_FUNDING_H = '## 2. No milestone is fully paid by the funding deadline\n\nThis only matters if the buyer paid part of a milestone: if nothing was paid at all, there is nothing to refund and the deal is simply cancelled. After a deal is accepted, the buyer has a funding deadline.'


def _refund_v4(cur: str) -> str:   # before the funding-deadline section was reworded (part-payments only)
    return cur.replace(_NEW_FUNDING_H, _OLD_FUNDING_H)


PREVIOUS_CONTENT = {"escrow-refund-policy": [_refund_v4] + [(lambda f: (lambda cur: f(_refund_v4(cur))))(f)
                                                          for f in (_refund_v1, _refund_v2, _refund_v3)],
                    "escrow-for-international-trade": [lambda cur: cur.replace(_NEW_FX, _OLD_FX)]}


def seed_blog_posts() -> None:
    try:
        from app.database import SessionLocal
        from app.models.content import BlogPost
        db = SessionLocal()
        try:
            added = 0
            for p in POSTS:
                cover = f"{COVER_BASE}/{p['slug']}.jpg"
                existing = db.query(BlogPost).filter(BlogPost.slug == p["slug"]).first()
                if existing:
                    if not existing.cover_image_url:   # add a picture, never replace one chosen in the admin
                        existing.cover_image_url = cover
                    earlier = {f(p["content"]) for f in PREVIOUS_CONTENT.get(p["slug"], [])}
                    if existing.content in earlier:   # still one of our earlier texts (not edited) → refresh it
                        existing.content = p["content"]
                    continue
                now = datetime.utcnow()
                db.add(BlogPost(slug=p["slug"], title=p["title"], excerpt=p["excerpt"], content=p["content"],
                                category=CATEGORY, author_name=AUTHOR, cover_image_url=cover,
                                is_published=True, published_at=now))
                added += 1
            db.commit()
            if added:
                logger.warning("Blog: added %d starter post(s)", added)
        finally:
            db.close()
    except Exception as exc:  # noqa: BLE001 — never block startup over blog content
        logger.warning("Blog seed skipped: %s", exc)
