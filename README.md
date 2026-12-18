<p align="center">
  <a href="http://cadd.zju.edu.cn/genova/">
    <img src="genova_frontend/public/genova-logo.svg" alt="Genova logo" width="320">
  </a>
</p>

<h1 align="center">Genova: an integrated platform for structure-based molecular generation and optimization with agent-assisted workflows</h1>

<p align="center">
  <a href="http://cadd.zju.edu.cn/genova/">Online platform</a> |
  <a href="https://zenodo.org/records/24141476">Docker images (Zenodo)</a> |
  <a href="deploy/README.en.md">Installation guide</a> |
  <a href="README.zh-CN.md">简体中文</a>
</p>

## Overview

**Genova is an integrated, end-to-end platform for structure-based molecular
design.** It brings protein preparation, molecular generation or optimization,
and candidate evaluation into a shared research workflow. Genova combines
SurfGen, ECloudGen, DELETE, and EPSO with the TarPass evaluation framework.
Researchers can access the online platform or install it locally.

## Platform features

**Protein Preparation → De Novo Generation or Lead Optimization → Evaluation & Screening**

| Module                       | Models and tools   | Description                                                                     |
| ---------------------------- | ------------------ | ------------------------------------------------------------------------------- |
| Protein Preparation          | Protein Context    | Prepare protein structures and binding pockets for downstream calculations.     |
| De Novo Generation           | SurfGen, ECloudGen | Generate molecular candidates from target protein structures.                   |
| Lead Optimization            | DELETE, EPSO       | Explore modifications to existing ligands in a structure-based design workflow. |
| Evaluation & Screening       | TarPass            | Evaluate and organize molecular candidates for further analysis.                |

The shared **Data Resources** and **Tasks & Results** pages support all
modules. Researchers can review inputs and parameters, track
job status, and download molecular results in CSV or SDF format,
depending on the module.

### Agent Assistant

Genova provides a conversational interface alongside the graphical interface.
Users can review proposed operations and confirmations in the interface.
See the platform's **User guide** for descriptions of the pages and controls.

## Local installation

Use the installation documentation that accompanies the downloaded release.
A published release is a fixed snapshot; a source checkout may contain newer
changes. Do not mix documentation and configuration files from different versions.

- [English installation and migration guide](deploy/README.en.md)
- [中文安装与迁移指南](deploy/README.md)
- [Optional administrator monitoring](deploy/monitoring/README.md)

## Documentation

### For developers and maintainers

These references describe the source implementation and historical maintenance
work. They are not required for ordinary use or installation of a published release.

| Document | Scope |
| --- | --- |
| [Frontend development](genova_frontend/README.md) | Interface development and build verification |
| [Source maintenance](deploy/MAINTENANCE.md) | Existing maintainer-only reference material |
| [Historical maintenance notes](deploy/HISTORY.md) | Version-specific changes and past incidents |
| [Backend](VERSE/backend/README.md) | Internal API and service implementation |
| [Runtime](VERSE/genova_runtime/README.md) | Internal runtime reference |
| [TarPass](VERSE/tarpass/README.md) | Module implementation reference |
| [Historical validation records](VERSE/tarpass/VALIDATION.md) | Archived validation and benchmark notes |

## License

Genova's own platform code is available under the
[Genova Academic Software License](LICENSE) for non-commercial research and
education, including permitted internal deployment and modification.
Commercial use and external redistribution require prior written permission.
Third-party components remain subject to their respective licenses.
See [third-party licenses](deploy/THIRD_PARTY_LICENSES.md) for details.
