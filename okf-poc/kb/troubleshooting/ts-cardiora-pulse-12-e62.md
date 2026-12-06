---
id: ts-cardiora-pulse-12-e62
type: troubleshooting
title: 'Cardiora Pulse-12 error E62: Wi-Fi sync timeout'
entity: cardiora-pulse-12
status: approved
version: 1
effective_from: '2026-10-10'
owner: Field Service Engineering
source:
  doc: inbox/cardiora/12-troubleshooting-pulse-12.md
  section: Error E62
approved_by: cardiora-import
approved_on: '2026-12-06'
languages:
- en
relations: []
facts:
- key: fault_code
  value: E62
  provenance: extracted
- key: meaning
  value: the Cardiora Pulse-12 could not reach the local access point or the Cardiora
    Hub within 30 seconds
  provenance: extracted
- key: escalate_to_service
  value: false
  provenance: extracted
- key: escalate_when
  value: Wi-Fi finds no networks at all after a factory network reset
  provenance: extracted
---

Error E62 (Wi-Fi sync timeout) on the Cardiora Pulse-12 means the Cardiora Pulse-12 could not reach the local access point or the Cardiora Hub within 30 seconds.

## Steps to fix E62 on the Cardiora Pulse-12

1. Check that Wi-Fi is on in the Cardiora Pulse-12 and the network is in range.
2. Check that the Cardiora Hub is powered on and connected over cellular or Ethernet.
3. Re-enter the Wi-Fi password, or move closer to the gateway, and retry the sync.

## When to send an engineer for E62

- No service visit is needed. Book one only if Wi-Fi finds no networks at all after a factory network reset.

Cardiora Health and its products are fictional; this is synthetic test data.
