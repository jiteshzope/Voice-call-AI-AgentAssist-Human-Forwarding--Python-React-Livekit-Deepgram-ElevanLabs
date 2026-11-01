"""Labelled retrieval corpus for a plumbing business (EN + DE) used by the F08 quality tests."""

from __future__ import annotations

SERVICES = """# Services and prices

## Boiler service
An annual boiler service (Wartung) costs 149 EUR including the flue gas measurement and takes about 90 minutes.

## Bathroom renovation
A complete bathroom renovation starts at 8,500 EUR. A free on-site consultation is included.

## Drain cleaning
Drain cleaning costs 95 EUR for the first hour, then 45 EUR for every additional half hour.

## Heat pump installation
We install air-source heat pumps from Viessmann and Vaillant. A typical installation costs 14,000 to 22,000 EUR
before subsidies, and we help with BAFA and KfW subsidy applications.
"""

HOURS = """# Opening hours and emergency service

## Opening hours
Our office is open Monday to Friday from 08:00 to 18:00 and on Saturday from 09:00 to 13:00.

## Notdienst
Unser Notdienst ist rund um die Uhr erreichbar. Die Anfahrtspauschale im Notdienst beträgt 89 EUR werktags und
129 EUR nachts, am Wochenende und an Feiertagen.

## Service area
We serve all Berlin districts and Potsdam. Outside Berlin a travel fee of 1.20 EUR per kilometre applies.
"""

WARRANTY = """# Warranty and payment FAQ

## Warranty
All installations come with a 5-year warranty on labour. Boilers carry the manufacturer warranty, which can be
extended to 10 years with the WartungsPlus plan (product code WP-2040).

## Payment methods
We accept bank transfer, EC card and invoices payable within 14 days.

## Cancellation policy
Appointments can be cancelled free of charge up to 24 hours in advance; later cancellations cost 40 EUR.
"""

DOCUMENTS = {"services-and-prices.md": SERVICES, "emergency-and-hours.md": HOURS, "warranty-faq.md": WARRANTY}

# (question, substring expected in the heading of a top-3 passage)
LABELLED_QUESTIONS = [
    ("How much does a boiler service cost?", "Boiler service"),
    ("What are your opening hours on Saturday?", "Opening hours"),
    ("Wie hoch ist die Anfahrtspauschale im Notdienst?", "Notdienst"),
    ("How long is the warranty on labour?", "Warranty"),
    ("Can I cancel my appointment free of charge?", "Cancellation"),
    ("Do you install heat pumps?", "Heat pump"),
    ("What does drain cleaning cost?", "Drain cleaning"),
    ("Which payment methods do you accept?", "Payment"),
    ("Do you also come to Potsdam?", "Service area"),
    ("WP-2040", "Warranty"),  # exact product code: found lexically
]

OTHER_BUSINESS_DOC = """# Other company
Our emergency call-out fee is 500 EUR. The warranty on labour is 1 year. A boiler service costs 999 EUR.
"""
