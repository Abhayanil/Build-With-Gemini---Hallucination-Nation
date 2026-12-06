---
id: ticket-noisy-trace-on-inverter-power
title: "Resolved ticket: noisy ECG trace at clinics running on inverter or generator power"
version: 1.0.0
status: approved
language: en
category: troubleshooting
source_type: ticket
source_ref: TKT-2291
tags: [noise, interference, inverter, generator, mains filter]
owner: support-team
approved_by: k.nair
updated: 2026-10-14
---

Summary of a resolved support ticket, kept because the same complaint came from four rural clinics in one month.

## Problem reported

- The ECG trace on the PulseKit P12 looked thick and fuzzy on every lead, but no fault code appeared.
- It happened only while the clinic was running on an inverter or a diesel generator.

## What fixed it

1. Unplug the charger and record on battery. This removed the noise at all four clinics.
2. Check that the mains filter is set to 50 Hz in Settings, then Recording.
3. Keep the patient cable at least 30 centimetres away from power cords and extension boards.
4. Ask the patient to keep mobile phones off the bed.

## When to raise a new ticket

- If the trace is still noisy on battery with the 50 Hz filter on, raise a ticket with priority medium and mention TKT-2291.
