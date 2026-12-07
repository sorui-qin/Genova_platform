<p align="center">
  <a href="http://cadd.zju.edu.cn/genova/">
    <img src="genova_frontend/public/genova-logo.svg" alt="Genova logo" width="320">
  </a>
</p>

<h1 align="center">Genova: an integrated platform for structure-based molecular generation and optimization with agent-assisted workflows</h1>

<p align="center">
  <a href="http://cadd.zju.edu.cn/genova/">Online platform</a>  · 
  <a href="https://zenodo.org/records/24141476">Docker images (Zenodo)</a>  · 
  <a href="deploy/README.en.md">Installation guide</a>  · 
  <a href="README.zh-CN.md">简体中文</a>
</p>

## Overview

**Genova is an integrated, end-to-end platform for structure-based molecular
design.** It brings protein preparation, molecular generation or optimization,
and candidate evaluation into a shared research workflow. Genova combines
SurfGen, ECloudGen, Delete, and EPSO with the TarPass evaluation framework.
Researchers can access the online platform or install it locally.

**Try Genova online:** [cadd.zju.edu.cn/genova/](http://cadd.zju.edu.cn/genova/)

## Platform features

**Protein preparation → Molecular generation or optimization → Candidate evaluation**

| Module                       | Models and tools   | Description                                                                     |
| ---------------------------- | ------------------ | ------------------------------------------------------------------------------- |
| Protein preparation          | Protein Context    | Prepare protein structures and binding pockets for downstream calculations.     |
| De novo molecular generation | SurfGen, ECloudGen | Generate molecular candidates from target protein structures.                   |
| Lead optimization            | Delete, EPSO       | Explore modifications to existing ligands in a structure-based design workflow. |
| Candidate evaluation         | TarPass            | Evaluate and organize molecular candidates for further analysis.                |

Genova provides a shared data center, task queue, and results interface
across these modules. Researchers can review inputs and parameters, track
job status, and download molecular results in CSV or SDF format,
depending on the module.

### Agent-assisted workflows

Researchers can use the visual interface directly or interact with the integrated
AI agent in plain language to plan and carry out de novo generation or multi-round
optimization workflows. The agent also helps explain parameters, interpret results, and
troubleshoot tasks. It supports user review and approval at critical stages,
allowing researchers to inspect proposed operations before approving execution.

## Local installation

The prebuilt Docker images are available for download from
[Zenodo](https://zenodo.org/records/24141476). The release archive includes the application
images, model dependencies, weights, deployment configuration, and supporting
documentation. It is self-contained for offline installation; cloning this
repository or rebuilding the model environments is not required. The archive
is a fixed release snapshot; the current source may contain newer changes.

### Requirements

- Linux (x86_64), Docker Engine, and Docker Compose 2.30 or newer.
- A compatible NVIDIA GPU and driver, with the
  [NVIDIA Container Toolkit](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/install-guide.html)
  configured for Docker.
- OpenSSL and sufficient disk space for the archive, loaded images, and
  persistent data.

The default deployment uses one shared GPU. See the
[GPU compatibility notes](deploy/SURFGEN_COMPATIBILITY.md) before installing
on a different GPU architecture. Windows users can also refer to the
[WSL 2 instructions](deploy/README.en.md#windows--wsl-2).

### Quick start

**1. Download and import the release.**

Download the offline release archive from
[Zenodo](https://zenodo.org/records/24141476) and extract it. Run the commands
below from the extracted directory containing `compose.yml`, `.env.example`,
`SHA256SUMS`, and `images.tar.gz`.

```bash
sha256sum -c SHA256SUMS
docker image load -i images.tar.gz
```

Use the Compose file and configuration template packaged with the downloaded
images, not those from a different Git revision or release.

**2. Configure the installation.**

```bash
test ! -e .env && cp .env.example .env
chmod 600 .env
openssl rand -hex 32
openssl rand -hex 32
openssl rand -hex 32
```

Edit `.env` and assign a different generated value to each of
`POSTGRES_PASSWORD`, `REDIS_PASSWORD`, and `JWT_SECRET`. Keep the packaged
`IMAGE_REPOSITORY` and `PLATFORM_VERSION` values. Change `WEB_PORT` only if
port 18001 is unavailable. For an existing installation, preserve the original
secrets instead of generating new ones.

**3. Select GPU assignment and start Genova.**

New release bundles include `configure-gpu.sh`, which tests native CDI first
and falls back to a working legacy GPU request. The chosen Compose files are
saved in .env. Older bundles without the helper retain their original GPU configuration.

```bash
if [ -f configure-gpu.sh ]; then bash configure-gpu.sh || exit 1; fi
docker compose --env-file .env config --quiet
docker compose --env-file .env up -d --no-build --pull never --wait
docker compose --env-file .env ps
```

Open **[http://localhost:18001/genova/](http://localhost:18001/genova/)**,
or use the host address and configured port for a remote installation.
For local Agent use, configure a supported model API in Settings.

See the installation guides for validation, GPU troubleshooting, updates,
and data migration. Do not delete the Docker volumes when preserving an
existing installation.

## Documentation

| Document                                                                      | Contents                                                        |
| ----------------------------------------------------------------------------- | --------------------------------------------------------------- |
| [English installation guide](deploy/README.en.md)                              | Installation, validation, WSL 2, troubleshooting, and migration |
| [中文项目主页](README.zh-CN.md)                                                | 平台简介、安装、故障排查与迁移步骤                              |
| [Deployment and release maintenance](deploy/README.md)                         | Image builds, distribution, and maintenance                     |
| [Backend](VERSE/backend/README.md) · [Runtime](VERSE/genova_runtime/README.md) | Platform APIs, task execution, and integration                  |
| [TarPass](VERSE/tarpass/README.md)                                             | Candidate evaluation and postprocessing                         |
| [Third-party components](deploy/THIRD_PARTY_LICENSES.md)                       | Third-party license and attribution information                 |

## License

Genova's own platform code is available under the
[Genova Academic Software License](LICENSE) for non-commercial research and
education, including permitted internal deployment and modification.
Commercial use and external redistribution require prior written permission.
Third-party components remain subject to their respective licenses.
See [third-party licenses](deploy/THIRD_PARTY_LICENSES.md) for details.
