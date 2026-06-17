# Validation report — BBCC07249_WD.pdf (page 0)

Netlist: **3960 nets**, largest **921 nodes**; 2071 labels matched, 473 unmatched.
Inspected 6 nets (5 over-merge suspects + 1 clean control).

**Verdict: the reconstruction is broken in the dense areas.** Two root failure
modes dominate, both predicted by the `netlist-algorithm` skill's known
over-merging limitation.

## Failures by category

### decoration-as-wire (2 nets) — component illustrations enter as wiring
Detailed component drawings (housings, pin-matrix grids, 3D part illustrations)
are extracted as line segments and unioned into one huge net.
- **net 120** — 921 nodes / 28 labels: the *AC ROOF UNIT (RTU)* illustration +
  15-pin grid + X1 connector. [crop](BBCC07249_WD.net120.png)
- **net 166** — 595 nodes / 7 labels: the red *KN0046143* junction-block
  illustration + J1 connector. [crop](BBCC07249_WD.net166.png)

### over-merge + false-merge-at-crossing (3 nets) — bus crossings fuse signals
In the connector buses, many wires cross. Union-find unions every snapped shared
point, so wires that merely **cross without a junction dot** are treated as
connected, collapsing distinct connectors into one net.
- **net 183** — 804 nodes / 69 labels: connectors **A1, A2, A3** (HSG1W/HSG24W/HSG32W)
  + C1/C2/C6 fused through the bus. [crop](BBCC07249_WD.net183.png)
- **net 231** — 617 nodes / 63 labels: **X7, X8, X9, X22, A1, L1** fused.
  [crop](BBCC07249_WD.net231.png)
- **net 250** — 413 nodes / 19 labels (~15% of the page): a whole relay/fuse bank
  fused via its routing bus. [crop](BBCC07249_WD.net250.png)

## Negative control (correct)
- **net 254** — single **RD-35,0** wire to a ring terminal (X8', Ø10mm). Isolated
  wires away from buses reconstruct correctly. [crop](BBCC07249_WD.net254.png)

## Takeaway
Both failure modes are well understood and map directly to roadmap items #1
(wire-vs-decoration filtering by stroke width/color) and #2 (junction semantics:
only union at junction dots, not plain crossings). Run **`netlist-fix-plan`** on
`BBCC07249_WD.validation.json` for the prioritized code-change plan.
