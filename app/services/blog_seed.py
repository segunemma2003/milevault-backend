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

Deals on Bondrova use US dollars as the base, which keeps the price clear for both sides wherever they are. Each user can view amounts in their own currency, including Nigerian naira. Funding and withdrawals go through licensed payment providers; Bondrova is an escrow service, not a payment gateway.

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
]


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
