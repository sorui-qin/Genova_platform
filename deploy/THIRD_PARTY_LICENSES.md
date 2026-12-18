# Third-party components in Genova 1.0.0

This is a provisional, **non-exhaustive** record for the Genova 1.0.0 release
candidates. It describes selected components, their published terms and the
permissions reported by the maintainer. It is not a complete bill of materials
or a substitute for the applicable license texts. Component facts below were
checked against the build configuration, local artifacts and upstream sources
on 2026-11-27; the final image contents and digests still need to be verified.

The Genova Academic Software License permits non-commercial research and
educational use, modification, and internal sharing within a research group.
Commercial use and external redistribution of the covered platform materials
require prior written permission. Third-party components remain subject to
their upstream terms and any applicable authorization. This statement does not
change rights granted directly under
licenses such as MIT, GPL or CC BY 4.0, and it does not itself grant recipients
any additional rights. A permission for Genova to redistribute a component
does not, by itself, establish that recipients may sublicense, redistribute
or commercially use it.

## Models and computational tools

### SurfGen

The [upstream SurfGen source license](https://github.com/OdinZhang/SurfGen/blob/main/LICENSE)
is MIT, copyright © 2023 HaotianZhang. The copyright and permission notices
must accompany copies or substantial portions of the covered software. The
release build copies SurfGen code and a checkpoint into its Worker image
([build recipe](https://github.com/sorui-qin/Genova_platform/blob/8dd571bd01880a1cb4a228bfd48e750a8052168d/deploy/surfgen.Dockerfile)). The MIT statement for the source does not
by itself establish the terms of every checkpoint, dependency or bundled
tool. The checkpoint's provenance and applicable terms remain to be confirmed.

### MSMS

MSMS is a separate, closed-source component used for molecular surfaces. The
release build copies `/usr/local/bin/msms` from the SurfGen source image; the
maintainer also verified an MSMS executable in the candidate DELETE image.
Those checked executables have the following SHA-256, matching the local
`SurfGen/vendor/msms/msms.x86_64Linux2.2.6.1.staticgcc` artifact:

```text
739b88d8195b89ee5a9c00ef7b986f6bb9d32f7d3b200f457781c98b95958088
```

The local archive named `msms_i86_64Linux2_2.6.1.tar.gz` has release notes for
2.6.1, while its older README is headed 2.5.7. That README describes an
individual scientific-research license and prohibits transfer to others. An
[older Scripps MSMS license page](https://ccsb.scripps.edu/msms/license/)
describes free academic and teaching use and directs commercial researchers
to the author.

The [current MSMS license](https://sannerlab.github.io/software/msms/license.html)
describes academic research and teaching use for eligible people at
universities and other non-profit academic or research institutions. It
requires separate permission for other use, including use by or on behalf of a
commercial entity; it does not grant redistribution, sublicensing or
transfer without written authorization. It also specifies exclusions and
attribution conditions. The current page and the historical archive are
distinct evidence; this record does not decide which public terms govern a
particular copy or how they interact with a separate agreement.

The maintainer states that written authorization to redistribute MSMS has
been obtained. Its text and conditions were not reviewed for this record, so
the rights of individual recipients, commercial use and any onward
redistribution or sublicensing remain to be confirmed from that authorization
and the rights holder. The final release images should be checked against the
hash above.

### DELETE

The [public DELETE upstream source](https://github.com/OdinZhang/Delete/blob/main/LICENSE)
is offered under the MIT license, copyright © 2022 HaotianZhang. Its notice
must accompany copies or substantial portions of the covered software. The
Genova DELETE image contains modified model code and a checkpoint; their exact
provenance and terms should not be inferred solely from the public repository's
license.

The maintainer reports permission to publicly redistribute the actual model
code and weights packaged in Genova. The authorization text and conditions
were not reviewed for this record. In particular, recipient rights and any
permission to sublicense, redistribute or use the model commercially remain
to be established from the applicable authorization.

### ECloudGen and EPSO

No repository-wide license was found in the inspected
[public ECloudGen code repository](https://github.com/OdinZhang/ECloudGen_official)
as of 2026-11-27. Public availability alone does not establish a code license.
The maintainer reports permission to publicly redistribute the ECloudGen code
and weights packaged in Genova, but the authorization text and its conditions
were not reviewed. Downstream rights under that authorization remain to be
confirmed. Genova applies a runtime patch to the code, and EPSO also includes
ECloudGen model components ([ECloudGen build recipe](https://github.com/sorui-qin/Genova_platform/blob/8dd571bd01880a1cb4a228bfd48e750a8052168d/deploy/ecloudgen.Dockerfile),
[EPSO build recipe](https://github.com/sorui-qin/Genova_platform/blob/8dd571bd01880a1cb4a228bfd48e750a8052168d/deploy/epso.Dockerfile)).

The following two local checkpoint files have MD5 checksums matching the files
listed in [Zenodo record 16846544](https://zenodo.org/records/16846544),
whose [record API metadata](https://zenodo.org/api/records/16846544) identifies
**Creative Commons Attribution 4.0 International (CC BY 4.0)**. These are file
identity checks against the published checksums; they do not establish the
license for the code repository or for other checkpoints.

| Local checkpoint | MD5 |
| --- | --- |
| `32_ldm_4channel_ddpm_100.pt` | `2db30ba8a06859813a683c07d8156c71` |
| `ecloudgen_decipher_ckpt` | `5a7772a63e18c1ff1fb47be655931690` |

The record credits Odin Zhang and Yuntao Yu. When sharing these files, retain
the applicable attribution and license notices, link to the record and
[CC BY 4.0 terms](https://creativecommons.org/licenses/by/4.0/legalcode.en),
and indicate changes as required by that license. CC BY 4.0 permits commercial
use of the licensed material subject to its terms; the separate code or other
components may have different terms.

### TarPass

The incorporated TarPass code is covered by the [MIT license retained in the
repository](https://github.com/sorui-qin/Genova_platform/blob/8dd571bd01880a1cb4a228bfd48e750a8052168d/VERSE/tarpass/LICENSE), copyright © 2025 Rui Qin. The
[upstream project](https://github.com/sorui-qin/TarPass) also identifies an
MIT license. Its copyright and permission notices must accompany copies or
substantial portions of the covered software. TarPass's external tools and
incorporated third-party files have their own terms.

### GNINA

The TarPass build defaults to downloading the [GNINA v1.3 executable](https://github.com/gnina/gnina/releases/tag/v1.3)
and the EPSO image reuses the TarPass environment. The GNINA v1.3 project
describes its software as GPL and Apache licensed, but says that use of
Open Babel necessitates the GPL and that an Apache-only version requires
removing all references to Open Babel from the source
([v1.3 license statement](https://github.com/gnina/gnina/blob/v1.3/README.md#license)).
Its v1.3 tree includes [GPL version 2](https://github.com/gnina/gnina/blob/v1.3/LICENSE.GNU)
and [Apache 2.0](https://github.com/gnina/gnina/blob/v1.3/LICENSE.APACHE)
texts.

The executable reports `v1.3 master:97fa6bc+`; `97fa6bc` matches the v1.3
tag, but GNINA's `cmake/version.cmake` appends `+` when tracked files have
local changes. The exact changes used for this upstream binary have not been
identified. The release package includes the unmodified tag as
`sources/gnina-v1.3-tag-baseline.tar.gz` for reference; it is not verified as
the complete corresponding source of that executable. Do not treat the downloaded executable as Apache-only merely
because GNINA also offers Apache terms. Determine the exact binary and corresponding source,
including applicable Open Babel and other bundled components, and satisfy the
relevant license notices and source-distribution obligations. An overridden
`GNINA_URL` must be checked separately.

## Infrastructure and GPU runtime

### Redis

The candidate uses Redis 7.4.9; the Compose reference `redis:7-alpine` is a
floating tag, so the final image digest and actual version must be verified.
For Redis 7.4.x, upstream identifies a choice of **Redis Source Available
License 2.0 (RSALv2)** or **Server Side Public License 1.0 (SSPLv1)** for
the relevant newer Redis project contributions. Earlier contributions retain
their own stated terms. See the [7.4.9 license text](https://github.com/redis/redis/blob/7.4.9/LICENSE.txt)
and [upstream version-specific license summary](https://github.com/redis/redis#code-contributions).

RSALv2 has restrictions concerning making the software's functionality
available to third parties, including certain distributions and services;
SSPLv1 has source-availability conditions, including provisions for offering
functionality as a service. The applicable choice and compliance for this
particular distribution and deployment have not yet been recorded. These
licenses do not give a blanket BSD grant for Redis 7.4.9.

### PostgreSQL

The candidate uses PostgreSQL 16.14; `postgres:16-alpine` is also a floating
tag, so verify the final digest and version. PostgreSQL is distributed under
the [PostgreSQL License](https://www.postgresql.org/about/licence/), which
requires retention of its copyright, permission and disclaimer text in copies.
The container's operating-system packages and other additions have their own
licenses.

### NVIDIA CUDA

The release build uses NVIDIA CUDA 12.1.1 base or runtime images for SurfGen,
ECloudGen and TarPass, while the cleaned DELETE build uses CUDA 11.3.1 runtime
([SurfGen](https://github.com/sorui-qin/Genova_platform/blob/8dd571bd01880a1cb4a228bfd48e750a8052168d/deploy/surfgen.Dockerfile), [ECloudGen](https://github.com/sorui-qin/Genova_platform/blob/8dd571bd01880a1cb4a228bfd48e750a8052168d/deploy/ecloudgen.Dockerfile),
[TarPass](https://github.com/sorui-qin/Genova_platform/blob/8dd571bd01880a1cb4a228bfd48e750a8052168d/VERSE/tarpass/Dockerfile),
[DELETE](https://github.com/sorui-qin/Genova_platform/blob/8dd571bd01880a1cb4a228bfd48e750a8052168d/VERSE/delete-worker.Dockerfile)). EPSO also reuses components from
the ECloudGen and TarPass images. Check the final images for the actual CUDA
components and any separately licensed NVIDIA libraries.

NVIDIA publishes separate archived toolkit agreements for
[CUDA 11.3.1](https://docs.nvidia.com/cuda/archive/11.3.1/eula/index.html) and
[CUDA 12.1.1](https://docs.nvidia.com/cuda/archive/12.1.1/eula/index.html).
The agreements specify which portions may be redistributed and under what
conditions, including the toolkit supplement and its attachments. They also
address Linux-specific redistribution and components with separate terms.
The candidate DELETE image also contains `/NGC-DL-CONTAINER-LICENSE`, the
NVIDIA Deep Learning Container License; a copy is provided in the release
package under `licenses/NVIDIA.DeepLearningContainer.LICENSE`. Check the
corresponding NVIDIA terms for every final image and shipped component. Neither
the Genova platform license nor this document relicenses NVIDIA software.

## Work still needed for a release

Before relying on this notice as a release inventory, identify every component
in each final image, including operating-system, Python, Conda and frontend
packages, executables, model code, weights and data. Record the image digests,
component versions and applicable licenses; verify the separate permissions
and their recipient scope. Supply the required license texts, attribution,
notices, and corresponding source or source offers where the applicable terms
require them. The status of unlisted dependencies and the completeness of the
source and notice delivery have not been established by this document.
