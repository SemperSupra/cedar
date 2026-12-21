# BR-13 public OCI qualification receipts

Candidate image build source [4ba7f89](https://github.com/SemperSupra/cedar/commit/4ba7f891972ac2d5dc68dfaac1c7bc4580615de8). Linux amd64. Base python@sha256:632b142d1919e68b62ff253ce73cec78dc0ea7ae7809f096f50e36311ac3d0b2. Cedar counter fixture SHA-256 29a38df816a1ec53e1cb9bafe57cb254f03c7507979b5550fee00f8c09457d34.

| Image digest | Evidence and venue |
|---|---|
| `ghcr.io/sempersupra/cedar-browser-rdte-qt@sha256:91429f114a53e5d6f61a1cc67f9d9f9b99050f7a1d794a977a798bf09b387d58` | [Docker Ubuntu 24.04 job 156576426639](https://github.com/SemperSupra/cedar/actions/runs/50741155888/job/156576426639) PASS before publish and after exact authenticated pull; anonymous pull PASS; Qt 6.9.3 counter and page/profile teardown passed. |
| `ghcr.io/sempersupra/cedar-browser-rdte-playwright@sha256:341204e7daf4fe7af43710923db019cbefa0c02b348dfdc293ebae15e03104bc` | [Docker job 156576426900](https://github.com/SemperSupra/cedar/actions/runs/50741155888/job/156576426900) build and public pull PASS, sandbox launch FAIL. [Rootless Podman 3.4.4 Ubuntu 22.04 job 156577466956](https://github.com/SemperSupra/cedar/actions/runs/50741479614/job/156577466956) PASS with unchanged image digest, network disabled and normal Chromium sandbox requested. Chromium 151.0.7922.34, Playwright 1.62.0, zero page errors. |
| `ghcr.io/sempersupra/cedar-browser-rdte-combined@sha256:eda7b0e3f8d942d1d2f1b6db7ebede75bada2db637d2559784e6c3e1cb2179c1` | [Docker job 156576427200](https://github.com/SemperSupra/cedar/actions/runs/50741155888/job/156576427200) build and public pull PASS, Qt portion PASS, Chromium sandbox launch FAIL. [Rootless Podman 3.4.4 Ubuntu 22.04 job 156577467343](https://github.com/SemperSupra/cedar/actions/runs/50741479614/job/156577467343) both Qt and Chromium PASS with unchanged image digest, ordinary rootless runtime, network disabled and sandbox requested. |

Use the observed venue-specific Docker or rootless Podman runtime defaults. No host sandbox, seccomp, or browser security configuration weakening. No private inputs, no live sites, no paid resources, no application/device adequacy claim. Public anonymous pull was observed for all 3 corrected images. Image tags are source-addressed candidates, consumers should use digest. Package-level SPDX inventories enumerate 192 Qt, 214 Playwright and 236 combined installed Debian/Python packages; they do not inventory all embedded browser binaries. Base digest and source recorded. No complete binary-level SBOM or signed provenance claimed.

The first run [50740694110](https://github.com/SemperSupra/cedar/actions/runs/50740694110) published all three images and anonymous-pulled successfully but browser gates failed (GLib missing in Qt; libatomic missing in combined; Playwright browser sandbox). The corrective dependency/linkage gate resolved Qt/combined. Docker venue Chromium sandbox failure was retained and a separate standard rootless OCI venue passed. First-run image digests are retained only as failed candidates in the original receipts.

All original public workflow archives below were independently downloaded, SHA-256 compared with GitHub artifact service and inspected. Archive expiry applies to Actions copies; this directory retains the checked bytes.

| Archive | Artifact ID | SHA-256 | Original expiry UTC |
|---|---:|---|---|
| [cedar-oci-playwright-50740694110.zip](cedar-oci-playwright-50740694110.zip) | 17412575821 | `sha256:ac19000cf4524b0a44665fe8a35345b22ce3f1760783138e03b6bb6321c56c16` | 2026-12-28T06:10:48Z |
| [cedar-oci-qt-50740694110.zip](cedar-oci-qt-50740694110.zip) | 17411843306 | `sha256:f19464373d58e26b3acfb3341fea19fbe7c7f82a9185c916f5c4be05e5569588` | 2026-12-28T06:11:01Z |
| [cedar-oci-combined-50740694110.zip](cedar-oci-combined-50740694110.zip) | 17411084863 | `sha256:200aab5e2a702f7cdb06a06d390ac308644af43ba9bd2eaae50cdf4e4fa7cbaf` | 2026-12-28T06:11:00Z |
| [cedar-oci-combined-50741155888.zip](cedar-oci-combined-50741155888.zip) | 17412930830 | `sha256:410c8904cd96a6334f577e3c3ad32b135cd43cebf6fd2bff3d07ee9e5a82ae6e` | 2026-12-28T06:14:31Z |
| [cedar-oci-playwright-50741155888.zip](cedar-oci-playwright-50741155888.zip) | 17412152279 | `sha256:0c26536be7cd89ad396f0e5c7b8fc4e5738c0c43eaa529ab8259fb294c552eb3` | 2026-12-28T06:14:26Z |
| [cedar-oci-qt-50741155888.zip](cedar-oci-qt-50741155888.zip) | 17411663783 | `sha256:48e4a88e40cdf6dd3b86030cdb4060520e7e358908e645f3e13544800cd323dd` | 2026-12-28T06:14:50Z |
| [cedar-rootless-playwright-50741479614.zip](cedar-rootless-playwright-50741479614.zip) | 17412677625 | `sha256:ece64d343b819641985759a0175309f380a04d69132cfdc2034d171ed831df65` | 2026-12-28T06:15:56Z |
| [cedar-rootless-combined-50741479614.zip](cedar-rootless-combined-50741479614.zip) | 17411998042 | `sha256:93eb767b09e7ca96c6cea9280220bfc75e9ee7e75a56d703e2bb0f5d76591671` | 2026-12-28T06:16:08Z |
