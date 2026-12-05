---
id: fault-e-101-lead-off
title: "Fault code E-101: lead off or poor electrode contact"
version: 1.2.0
status: approved
language: en
category: troubleshooting
tags: [e-101, lead off, electrode, fault code]
owner: support-team
approved_by: k.nair
updated: 2026-10-28
---

Fault code E-101 on the PulseKit P12 means one or more electrodes are not making good contact with the patient. The screen shows which lead is affected.

## What E-101 means

- The device measures electrode impedance before recording. E-101 appears when any electrode reads above 50 kilo-ohms.
- Recording is blocked until the fault clears.
- It is the most common fault and is almost never a hardware failure.

## Steps to fix E-101

1. Read the lead name shown on the screen, for example V3 or LL.
2. Press the electrode for that lead firmly and check that the clip is fully snapped on.
3. If the skin is hairy, oily or sweaty, shave or clean the spot with a spirit swab, let it dry, and apply a new electrode.
4. Check that the electrode gel is not dry. Do not use electrodes from a pouch opened more than 30 days ago.
5. Check the patient cable for a bent pin or a cut, and reseat the cable connector until it clicks.
6. Tap Retry on the screen. The fault clears within 5 seconds when contact is good.

## When to escalate E-101

- If E-101 stays on the same lead after changing the electrode and with a different patient cable, the lead input may be damaged.
- Raise a ticket with priority medium and log a device fault with code E-101 and the affected lead name.
- If E-101 shows on all leads at once, replace the patient cable, part number PC-10, before raising a ticket.
