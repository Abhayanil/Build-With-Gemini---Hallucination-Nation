---
id: spec-cardiora-hub
type: product_spec
title: Cardiora Hub specifications (v1)
entity: cardiora-hub
status: approved
version: 1
effective_from: '2026-09-01'
effective_to: '2027-01-31'
owner: Connectivity & Cloud Systems
source:
  doc: inbox/cardiora/03-hub-spec-sheet.md
  section: Technical Specifications
approved_by: cardiora-import
approved_on: '2026-12-06'
languages:
- en
relations:
- kind: applies_to
  target: spec-cardiora-pulse-3
- kind: applies_to
  target: spec-cardiora-pulse-12
facts:
- key: category
  value: cellular and Wi-Fi ECG gateway
  provenance: extracted
- key: supported_devices
  value: Cardiora Pulse-3 and Cardiora Pulse-12
  provenance: extracted
- key: battery_backup_hours
  value: 10
  unit: hours
  provenance: extracted
- key: connectivity
  value: dual Nano-SIM 4G LTE with 2G fallback, Wi-Fi 2.4 GHz and Ethernet RJ45
  provenance: extracted
- key: weight_g
  value: 390
  unit: g
  provenance: extracted
- key: ip_rating
  value: IP52
  provenance: extracted
- key: buffer_studies
  value: 2500
  unit: ECG studies
  provenance: extracted
---

Cardiora Hub is a cellular and Wi-Fi gateway from Cardiora Health. It collects ECG recordings from the Cardiora Pulse-3 and Cardiora Pulse-12 and uploads them securely for remote reporting on Cardiora Read (spec sheet SPEC-HUB-V1, 1 September 2026 to 31 January 2027).

## Cardiora Hub specifications

- Supported devices: Cardiora Pulse-3 and Cardiora Pulse-12.
- Power: mains, with 10 hours on the internal backup battery.
- Connectivity: dual Nano-SIM 4G LTE with 2G fallback, Wi-Fi 2.4 GHz, and Ethernet (RJ45).
- Weight: 390 g.
- Ingress protection: IP52.
- Local storage buffer: up to 2500 ECG studies during network outages.
- Replaced by spec sheet SPEC-HUB-V2 from 1 February 2027.

Cardiora Health and its products are fictional; this is synthetic test data.
