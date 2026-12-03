# Threats to validity and ethics (draft)

## Threats to validity

**Internal.**
- *Tool crashes in repetition 4.* 8 of 7,700 result rows are affected by Go-runtime crashes in the Docker CLI: 6 spurious detections in pgdump `native_toc` and 2 false positives in mariabackup `native` (`mariabackup_069`, `mariabackup_070`). Four pgdump `native_read` truncate rows also carry Go traces but are correct detections. We report raw and adjusted numbers side by side (`detection_all_reps_raw_vs_adjusted.csv`), and timing excludes the two false-positive rows. Repetition 1 has 0 false positives (0/70 clean per tool).
- *Determinism.* Detection is deterministic in repetition 1, so the five repetitions mainly measure timing and crash noise, not independent samples of detection. Statistical tests on detection therefore treat backups, not repetitions, as the unit.
- *Measurement noise.* CPU figures are noisy because other processes ran on the same laptop. No cold-cache or idle-machine runs were made, so absolute times are indicative.
- *Experiment chain.* The `make experiment` target was never run end to end as one invocation; stages were run separately. `make all` reproduces the analysis from the stored result files only.

**Construct.**
- *Detection means "flagged", not "diagnosed".* A tool that crashes is counted as a flag, which is why the anomaly rows matter.
- *Alterations are synthetic.* The five alteration types (truncate, bitflip, delete_segment, modified_rows, tampered_consistent) are our model of corruption and attack. Real ransomware or storage faults may differ. `modified_rows` exists for pgdump only.
- *tampered_consistent assumes a specific attacker:* one who can rewrite the backup and its stored checksum but has no signing key. An attacker with the key defeats `sha256_gpg` too.
- *Object-lock tests* cover one MinIO version (RELEASE.2025-10-15T17-29-55Z) and four trials of the shorten-then-delete operations (repetitions 2–5). The governance-mode result describes this version's behaviour, not S3 in general.

**External.**
- Three tools (pg_dump, pgBackRest, mariadb-backup), one PostgreSQL and one MariaDB version, one synthetic dataset, one machine under Docker Desktop on WSL2. Backups are small compared with production; per-backup times will grow with size, and the ranking between approaches may change at scale.
- 288 backups (210 clean, 78 altered) meet the project's 200+/50+ target but give wide Wilson intervals for small cells. Per-tool differences between `sha256` and `sha256_gpg` are not significant after Holm correction (raw p = 0.031, Holm p = 0.47); only the pooled difference is (0 vs 18 discordant, p = 7.6e-6).

**Conclusion validity.**
- Exact McNemar tests with Holm correction within a family; paired Wilcoxon for timing with rank-biserial effect size. Multiple comparisons are the main risk, so we report both raw and corrected values.

## Ethics

- All data are synthetic; no personal data were used, and no real organisation's systems were attacked.
- The attacks (alteration, deletion, retention shortening) ran only against our own local Docker lab. Credentials, keys and `.env` files are git-ignored and are not part of the replication package; the signer's public key is published, the private key is not.
- The governance-mode finding (retention can be shortened with the bypass header before deleting) is a configuration weakness of a documented feature in an open-source product. We recommend compliance mode and have not tested other deployments. If the finding is judged to be a product defect, report it to the MinIO maintainers before wider publication.
- Dual use: the corruption harness could be misused. It only modifies files in the lab's own volumes and contains no evasion, persistence or network code.
- Honest reporting: anomalies (rep 4) and non-significant per-tool results are reported, not removed.
- Use of AI assistance: scripts and analysis drafts were produced with an AI assistant and reviewed and run by the authors; state this in the final paper in the way the course requires.
