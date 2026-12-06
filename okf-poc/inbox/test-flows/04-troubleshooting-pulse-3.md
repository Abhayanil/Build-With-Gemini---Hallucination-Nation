---
id: ts-cardiora-pulse-3-e21
type: troubleshooting
title: Cardiora Pulse-3 error E21
entity: cardiora-pulse-3
effective_from: 2026-09-15
owner: Customer Support Operations
source: {doc: TS-P3-2026-09, section: Error E21}
facts:
  - {key: fault_code, value: E21}
  - {key: meaning, value: electrode lost skin contact}
  - {key: escalate_to_service, value: false}
---
Check all three electrodes, clean the skin and reattach. Replace electrodes older than 24 hours.

---
id: ts-cardiora-pulse-3-e34
type: troubleshooting
title: Cardiora Pulse-3 error E34
entity: cardiora-pulse-3
effective_from: 2026-09-15
owner: Customer Support Operations
source: {doc: TS-P3-2026-09, section: Error E34}
facts:
  - {key: fault_code, value: E34}
  - {key: meaning, value: battery below 5 percent}
  - {key: escalate_to_service, value: false}
  - {key: battery_threshold_percent, value: 5, unit: percent}
---
Connect the USB-C charger and wait 10 minutes before recording again.

---
id: ts-cardiora-pulse-3-e47
type: troubleshooting
title: Cardiora Pulse-3 error E47
entity: cardiora-pulse-3
effective_from: 2026-09-15
owner: Customer Support Operations
source: {doc: TS-P3-2026-09, section: Error E47}
facts:
  - {key: fault_code, value: E47}
  - {key: meaning, value: upload to Cardiora Hub failed}
  - {key: escalate_to_service, value: true}
  - {key: escalation_condition, value: error repeats three times}
---
Move within 5 metres of the Hub and restart Bluetooth. Raise a service ticket if it repeats three times.
