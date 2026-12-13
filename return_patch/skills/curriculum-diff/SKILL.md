---
name: curriculum-diff
description: Compare two verified curriculum editions, match course records, and classify supported changes with source evidence.
metadata:
  version: "1.0"
  policy: policy.yaml
  entrypoint: scripts/run.py
---

# Curriculum Diff

Read the comparison policy in [policy.yaml](policy.yaml) and run [scripts/run.py](scripts/run.py) with the two validated snapshots.

1. Check direct official same-course evidence for the supplied scope. Keep official replacement relationships and their applicable terms with the comparison.
2. Match a unique course code with a compatible normalized title. Preserve numbers, levels, track identifiers, and original display values.
3. Use names and descriptions to surface remaining candidates. Prefixes and suffixes from the policy can identify a review candidate without establishing identity. A strong reciprocal candidate can be reported as estimated. Route conflicting anchors, ties, and weak or incomplete evidence to review.
4. Compare credits, category, course code, title, and curriculum placement field by field. Report the known differences together and preserve uncertainty around absent values.
5. Report a course as added to or absent from the compared list only when the other snapshot covers the whole comparable scope and no plausible candidate remains. Retain the matching and source references for validation before publication.
