# Mapping of the experiment to standards (draft)

Wording of the controls was taken from secondary copies (GitHub mirrors, vendor pages). Before submission, check each control text against the primary source (csrc.nist.gov, cisecurity.org, owasp.org, cwe.mitre.org).

| Standard / control | What it asks | Our approach or result | Fit |
|---|---|---|---|
| NIST SP 800-53 r5 CP-9(d) | Protect confidentiality, integrity, availability of backup information; discussion names digital signatures and cryptographic hashes | `sha256` and `sha256_gpg`; object lock (RQ3) | Direct for integrity; availability via object lock |
| NIST SP 800-53 r5 CP-9(1) Testing for reliability and integrity | Test backup information at a defined frequency to verify media reliability and information integrity | native checks (`native_toc`, `native_read`, pgBackRest verify, mariabackup prepare) and `restore_*` | Direct. Our time-to-detect figures give the cost of choosing the frequency |
| NIST SP 800-53 r5 CP-9(2) Test restoration using sampling | Restore a sample of backups as part of contingency testing | `restore_basic`, `restore_compare` | Direct. Result: pgdump `restore_basic` 18/30, `restore_compare` 30/30 on altered backups, so a restore that only succeeds is not enough |
| NIST SP 800-53 r5 CP-9(8) Cryptographic protection | Cryptographic mechanisms to prevent unauthorized modification of backup information | `sha256_gpg` (78/78 detected, including 18/18 tampered_consistent) | Direct for modification; we do not test encryption |
| CIS Controls v8 11.3 Protect recovery data | Equivalent controls to the original data; encryption or data separation | signed checksums, separate MinIO bucket, object lock | Partial |
| CIS Controls v8 11.4 Isolated instance of recovery data | Keep an isolated copy | compliance-mode object lock (preserved against root); governance mode defeated by the two-step attack | Partial; RQ3 is the evidence |
| CIS Controls v8 11.5 Test data recovery (IG2, IG3) | Test recovery quarterly or more often on a sample | `restore_*` approaches and their per-backup cost | Direct |
| NIST CSF 2.0 RC.RP-03 | Verify integrity of backups before using them for restoration | all five approaches as the verification step | Direct |
| OWASP Top 10 2021 A08 Software and Data Integrity Failures | Assuming critical data is intact without verifying integrity | a backup restored without any check | Conceptual |
| CWE-354 Improper validation of integrity check value | Checksum not validated or validated wrongly | plain `sha256` stored next to the backup | Applies only if the check is skipped |
| CWE-345 Insufficient verification of data authenticity | Data accepted without proof of origin | `sha256` missed 0/18 tampered_consistent: attacker recomputes the hash | Our reading: a bare hash gives integrity against accidents, not authenticity; this is the finding behind `sha256_gpg` |
| NIST SP 800-218 SSDF PS.2 | Mechanism to verify software release integrity (hashes, signatures) | same technique, different asset (software releases, not database backups) | Weak: analogy only, say so in the paper |

## Sources
- https://github-wiki-see.page/m/NIST-SP-800-53-R5/NIST-SP-800-53-R5.github.io/wiki/CP-9-SYSTEM-BACKUP
- https://achowdh8.github.io/capstone/cp9
- https://www.stigviewer.com/controls/nist-800-53/CP-9(8)
- https://cas.docs.cisecurity.org/en/latest/source/Controls11/
- https://controls-assessment-specification.readthedocs.io/en/latest/control-11/control-11.5.html
- https://owasp.org/Top10/2021/A08_2021-Software_and_Data_Integrity_Failures/
- https://cwe.mitre.org/data/definitions/354.html and /345.html
- https://ce.prod.cloudaware.com/frameworks/nist-sp-800-53-r5/cp/09/ (CSF 2.0 RC.RP-03)
- https://www.digicert.com/content/dam/digicert/pdfs/nist-webinar-presentation-slides.pdf (SSDF PS.2 as hashes for release files)
