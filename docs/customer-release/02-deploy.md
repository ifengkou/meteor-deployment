# 阶段二：客户部署（首次安装／已有 SDK 更新）

执行方：客户运维／我方实施。第 1—6 节只用于全新 Linux AMD64 安装；已有完整 SDK 安装直接看[第 7 节](#7-已有环境更新)，不重新 prepare／init／license-init。本机 Docker Desktop 更新另见[本机 deploy](../local-release/02-deploy.md)。

在原生 Linux AMD64 上完成部署验收，保存本次制品摘要、完整包的 manifest（如有）和验收结果。

## 1. 主机和资料就绪

全新 Ubuntu 20.04 AMD64 主机可按 [主机环境准备](00-host-setup-ubuntu-20.04-amd64.md) 安装 Docker 并核验版本。

本次目标环境为 Docker Engine 24.0.7、Python 3.8.10，另需 tar、gzip、sha256sum、curl。AMD64 包固定携带 Compose v2.33.0，统一入口自动调用；系统 docker-compose 1.25.0 可保留，不另装 Python 3.12。命令需要 Docker 权限，安装根目录操作需要相应系统权限。

```bash
uname -m
docker version
python3 --version
```

`uname -m` 应为 `x86_64`，包内四镜像应为 `linux/amd64`；若检测为 `aarch64`，停止本次安装并重新核对主机。当前 DAT JNI 制品为 AMD64。提前核对磁盘、内存、模型推理容量、时钟同步、域名、证书与业务访问网络。

本次交付为一个包含四镜像、完整 Embedding、部署资产和约定凭据的私有 `tar.gz`，另附归档 `.sha256`。Chat 服务和业务配置仍按[资料准备](business-materials.md)落实。

以下在客户 Linux 的 root 运维会话执行（可先用 `sudo -i` 进入），仅用于全新安装；目标目录已有部署时停止，走更新流程。

## 2. 校验归档、解压并导入镜像

```bash
cd /absolute/transfer
sha256sum -c icp-diag-linux-amd64-candidate-20261027-1.tar.gz.sha256
mkdir -p /opt/icp-diag
tar --no-same-owner -xzf icp-diag-linux-amd64-candidate-20261027-1.tar.gz \
  -C /opt/icp-diag --strip-components=1
cd /opt/icp-diag
sh deployment/scripts/import-images.sh .
```

包内根下包含 `deployment/`、`images/`、`models/embedding/`、`manifest.json` 和 `SHA256SUMS`。导入脚本先验包，再加载并核对实际镜像 ID 和架构；缺件、摘要或架构不符时停止。镜像导入不需要授权、数据库或 Chat 服务在线。

## 3. 一条命令准备配置、目录和权限

```bash
python3 deployment/scripts/prepare-runtime.py
```

此脚本仅在目标 Linux 以 root 运行，默认安装根为脚本所在交付包的根目录，执行以下工作：

- 校验完整包、模型文件和已导入镜像，拒绝与目标机原生架构不同的包；检查实际 Metor UID/GID 为 21001、AI 为 21002。
- 从 manifest 自动填写本次四镜像引用及 `linux/amd64`，不再手工替换 `p6-local`。
- 从包内 `deployment/config/customer.env` 原样复用制作机 `runtime/config/docker.env` 中的 MYSQL_ROOT_PASSWORD、AI_DB_PASSWORD、METOR_DB_PASSWORD 和 JWT 密钥，生成 `runtime/config/docker.env`（0600）。AI_DB_URL 自动按实际密码进行 URL 编码。
- 自动填写目标机运行目录、授权根与模型路径；Embedding 直接只读挂载包内 `/opt/icp-diag/models/embedding`，无需另传模型包或复制权重。
- 创建业务数据、日志、工作和备份目录，设置指定目录数值 owner／mode；模型文件设为只读。不会递归改已有业务文件的 owner，不使用 chmod 777。
- 创建容器路径为 `/models/embedding` 的模型清单。航空业务 AI 在所有架构下默认开启；DAT 解密仅在 AMD64 默认开启。正式业务验收前完成模型服务和六场景配置。

相同配置下可重复执行；已有不同配置、非空目录属主不符或路径含软链接时拒绝覆盖。配置之后如经人工调整，不再用准备脚本重置它，按更新流程维护。源 env 不会整体进入交付包，不包含制作机路径、旧镜像、客户安装身份或签发私钥。

包内凭据与发行清单固定，采用客户约定的受控渠道交付，归档权限 0600、导出目录 0700；不提交 Git、不公开分发。生成的 env 是 Compose 格式，脚本负责特殊字符转义，不通过 shell `source` 加载。人工更改值时保留正确引号。

便携包自动使用 manifest 中的固定 AI 工具镜像，无须另设 LICENSE_TOOLS_IMAGE。授权根仍为 `/opt/icp-diag/runtime/license`，下一步显式初始化。还需由客户确认真实、稳定的 `/etc/machine-id` 与 SELinux 挂载策略；准备脚本不造机器标识、不修改防火墙。

## 4. 单独初始化授权

确认所有本安装 Metor／AI、源码进程与旧初始化任务都已停止：

```bash
sudo python3 deployment/scripts/local-stack.py \
  --env-file /opt/icp-diag/runtime/config/docker.env license-init
sudo python3 deployment/scripts/local-stack.py \
  --env-file /opt/icp-diag/runtime/config/docker.env license-init
```

首次应为 `INITIALIZED`，重复为 `ALREADY_INITIALIZED`。工具在固定 AI 镜像内断网调用 SDK，生成安装身份、32 字节主密钥及两份初始 clock，设置目录权限；宿主不安装 SDK，不需手工写 JSON。保留整个 `/opt/icp-diag/runtime/license`，不 copy 演示环境的身份和 key。

失败保留现场。`OUTCOME_UNKNOWN` 需停写后用同命令核对重试；已完成身份缺件或损坏时不靠删除目录重建，按[备份恢复](../backup-restore.md)处理。

## 5. 迁移并按顺序启动

```bash
python3 deployment/scripts/local-stack.py compose config --quiet
python3 deployment/scripts/local-stack.py compose up -d --wait mysql
python3 deployment/scripts/local-stack.py compose run --rm --no-deps ai-migrate
python3 deployment/scripts/local-stack.py compose up -d --no-deps --wait ai-runtime
python3 deployment/scripts/local-stack.py compose up -d --no-deps --wait metor
python3 deployment/scripts/local-stack.py compose up -d --no-deps --wait frontend
python3 deployment/scripts/local-stack.py compose ps
curl --fail http://127.0.0.1:18180/healthz
curl --fail http://127.0.0.1:18080/actuator/health/readiness
curl --fail http://127.0.0.1:18092/internal/health/ready
```

逐条确认成功，失败时不继续。AI 显式跑 Alembic，Metor 启动执行 Flyway。无商业许可时健康、登录和有鉴权的授权维护仍可用，受控业务拒绝。健康通过不等于商业许可有效。

项目名沿用 `icp-diag-local`；MySQL 使用该项目命名卷，两个库为 `metor_service`／`metor_ai`。已有卷不重放初始化 SQL，修改 env 密码不自动修改已有数据库账户。不要 `down -v` 或重建数据卷。

## 6. 客户访问入口与首管理员

默认前端监听 `0.0.0.0:18180`，局域网浏览器可使用客户主机 IP 访问；防火墙／安全组允许实际客户端来源。也可在操作电脑运行 SSH 隧道：

```bash
ssh -N -L 18180:127.0.0.1:18180 operator@customer-host
```

浏览器访问 `http://127.0.0.1:18180`。全新空用户库的第一次有效登录会创建首管理员；由授权实施人员先在受控入口完成，使用客户约定的强口令，再开放业务入口。已有库使用原管理员，无默认客户密码。

需要设置平台名称、标识、背景或布局时，按 [平台外观设置](../frontend.md#平台外观设置) 操作。

需要客户域名／TLS 时配置反向代理，统一代理页面与 API，并验收上传限制、长任务超时、路径和登录行为。同宿主代理可转发到 `http://127.0.0.1:18180`，远端代理使用客户主机 IP，并落实对应防火墙来源规则。发布端口由 FRONTEND_EXPOSED_PORT 配置。

Metor、AI 和 MySQL 保持本机维护端口，不为浏览器单独开放。入口方案、域名、证书续期负责人写入发行记录。

完成后进入[授权签发](03-license-issue.md)，再按[导入和最终验收](04-license-import.md)开通业务。

## 7. 已有环境更新

仅适用于已有完整 SDK 安装的 Linux 客户。保留数据库卷、业务文件、模型配置、密码、JWT 和整个 LICENSE_ROOT；原许可仍符合本次产品信任时无需重签。本机更新按[本机 deploy](../local-release/02-deploy.md)执行。

本次更新涉及部署脚本或 Compose 文件时，使用完整发行包，按第 7.1–7.3 节切换部署入口。`laptop` 内存配置需要新版部署入口和同一包中的 `compose.laptop.yaml`。第 7.4 节适用于只更换服务镜像的更新。

### 7.1 新包单独解压，不覆盖原运行目录

我方先按 [build](01-build.md)制作并验收新包。客户保留旧包和旧镜像，校验并导入新包。已有安装继续使用原 `runtime`，直接进入备份步骤。

以下在 Linux root 的同一 Bash 会话中逐条执行。示例使用 `release-20261209-1-amd64`，将 `/absolute/transfer` 改为实际交付文件目录。`ICP_OLD_STACK` 指向本次升级前实际使用的脚本，`ICP_ENV` 指向原运行配置。任一步失败先处理错误，再继续。

```bash
ICP_RELEASE=release-20261209-1-amd64
ICP_BUNDLE="/opt/icp-diag/releases/${ICP_RELEASE}"
ICP_ARCHIVE="icp-diag-${ICP_RELEASE}.tar.gz"
ICP_OLD_STACK=/opt/icp-diag/deployment/scripts/local-stack.py
ICP_ENV=/opt/icp-diag/runtime/config/docker.env

cd /absolute/transfer
sha256sum -c "${ICP_ARCHIVE}.sha256"
mkdir -p /opt/icp-diag/releases
mkdir "$ICP_BUNDLE"
tar --no-same-owner -xzf "$ICP_ARCHIVE" --strip-components=1 -C "$ICP_BUNDLE"
sh "$ICP_BUNDLE/deployment/scripts/import-images.sh" "$ICP_BUNDLE"

python3 "$ICP_OLD_STACK" --env-file "$ICP_ENV" compose config --quiet
python3 "$ICP_OLD_STACK" --env-file "$ICP_ENV" compose ps
```

脚本自动使用所属发行包的固定 Compose 和 manifest 中的 AI 工具镜像。每个包的部署文件配套使用，并始终显式指定原 env。实际配置的 WORKSPACE_RUNTIME_DIR、LICENSE_ROOT、模型与清单路径须为原安装绝对路径。

### 7.2 备份后再改运行 tag

暂停入口并等待任务完成，停止所有外部源码写入和旧初始化任务。用当前部署的脚本、Compose 和原 env 备份，校验通过后再切换版本：

```bash
ICP_BACKUP="/opt/icp-diag/runtime/backups/before-${ICP_RELEASE}"
python3 "$ICP_OLD_STACK" --env-file "$ICP_ENV" backup --keep-stopped \
  "$ICP_BACKUP" &&
  (cd "$ICP_BACKUP" && sha256sum -c SHA256SUMS)
```

备份目录必须不存在，成功后写入服务保持停止；失败停止升级。备份包含两库、文件、Chroma、私有配置与 SDK 状态；模型及旧镜像另行保留。备份 env 必须仍描述旧版本，已提前改 tag 时先用更新前配置核对恢复；不要把新 tag 误记成原运行版本。

已启用航空诊断文件挂载时，按[航空诊断文件配置](../../customer-docs/business-config.md#航空诊断文件配置)另行备份宿主机配置目录，并与本次备份一并保留。

备份和校验成功后，将 `ICP_STACK` 切换到目标发行包，`ICP_ENV` 仍指向原运行配置。

```bash
ICP_STACK="$ICP_BUNDLE/deployment/scripts/local-stack.py"
```

在**原完整 `runtime/config/docker.env`** 中，将 `AI_RUNTIME_IMAGE`、`METOR_IMAGE`、`FRONTEND_IMAGE` 更新为新包 `manifest.json` 中对应的 `images[].reference`。`MYSQL_IMAGE` 沿用原值，除非本次包含数据库升级。修改后的 env 继续由新版入口读取。

需要启用笔记本内存限制时，在同一份 env 中加入 `ICP_MEMORY_PROFILE=laptop`。如需降低知识库索引峰值，可将 `AI_EMBEDDING_MODELS_CONFIG_HOST_PATH` 指向的现有清单中相应模型的 `batchSize` 从 `16` 调为 `4`。已有安装的配置变更在原运行目录完成，跳过 `prepare-runtime.py` 和 `license-init`。

保留原密码、JWT、路径、端口和授权资料；不初始化、不删除 clock、不换身份。Shell 同名 *_IMAGE、METOR_PLATFORM、LICENSE_ROOT、LICENSE_TOOLS_IMAGE 变量可能覆盖直接 Compose／工具选择，文件配置方式下先清除这些残留 export。

### 7.3 迁移、重建和验收

目标版本要求迁移配置时，按该版本的升级说明完成迁移，再重建受影响的服务。

```bash
python3 "$ICP_STACK" --env-file "$ICP_ENV" compose config --quiet
python3 "$ICP_STACK" --env-file "$ICP_ENV" compose up -d --wait mysql
python3 "$ICP_STACK" --env-file "$ICP_ENV" compose run --rm --no-deps ai-migrate
python3 "$ICP_STACK" --env-file "$ICP_ENV" compose up -d --no-deps --wait ai-runtime
python3 "$ICP_STACK" --env-file "$ICP_ENV" compose up -d --no-deps --wait metor
python3 "$ICP_STACK" --env-file "$ICP_ENV" compose up -d --no-deps --wait frontend
python3 "$ICP_STACK" --env-file "$ICP_ENV" compose ps
```

逐条成功再继续；核对实际容器镜像、健康、Metor／AI 各自 ACTIVE、原数据、真实检索与航空业务。restart 不加载新镜像、环境或挂载。验收后记录本次包摘要、镜像 ID、迁移版本与所用工具目录。

在前端「系统信息」核对三个应用的版本和 Git 提交 ID 与新包 `manifest.json` 一致。启用 `laptop` 后，用 `docker stats --no-stream` 核对四个常驻容器的 `MEM USAGE / LIMIT`。后续每个运维会话都用本次的新 `ICP_STACK` 和原 `ICP_ENV`。

只回退兼容的业务镜像时保留当前最新授权资料、新工具及 manifest，按依赖顺序重建；已发生不兼容数据库／索引／文件迁移时，按[备份恢复](../backup-restore.md)在同宿主全新隔离目标恢复并对账。不能以旧 clock、重新初始化或 down -v 代替回退。

### 7.4 用镜像归档更新已有环境

适用于本次只交付服务镜像、现有部署资产仍适用的更新。以下以同时更新 Frontend 和 Metor 为例，继续使用当前部署入口和原运行 env。路径、tag 和归档文件名按实际交付填写。每条命令成功后再继续。

1. 在客户主机校验收到的归档，导入镜像并确认架构为 `linux/amd64`。

   ```bash
   RELEASE=release-20261116-1-amd64
   cd /absolute/transfer
   sha256sum -c SHA256SUMS
   docker load --input "metor-service_${RELEASE}_linux-amd64.tar"
   docker load --input "frontend_${RELEASE}_linux-amd64.tar"
   docker image inspect --format '{{.Id}} {{.Os}}/{{.Architecture}}' \
     "metor-service:$RELEASE" "metor-platform-frontend:$RELEASE"
   ```

2. 暂停入口，等在途任务结束，停止外部写入。用当前部署入口和旧 tag 完成备份，校验备份后再修改配置。备份目录必须为新目录。普通 `backup` 完成后会恢复原先运行的服务。

   ```bash
   ICP_STACK=/opt/icp-diag/deployment/scripts/local-stack.py
   ICP_ENV=/opt/icp-diag/runtime/config/docker.env
   ICP_BACKUP="/opt/icp-diag/runtime/backups/before-$RELEASE"
   python3 "$ICP_STACK" --env-file "$ICP_ENV" backup "$ICP_BACKUP"
   (cd "$ICP_BACKUP" && sha256sum -c SHA256SUMS)
   ```

3. 编辑原有 `$ICP_ENV` 中的两个镜像 tag。保留 AI Runtime、MySQL、模型、密码、路径和授权资料。清除 Shell 中同名的镜像变量，确保 Compose 读取文件中的值。

   ```dotenv
   METOR_IMAGE=metor-service:release-20261116-1-amd64
   FRONTEND_IMAGE=metor-platform-frontend:release-20261116-1-amd64
   ```

4. 校验 Compose 配置，停止旧 Frontend 和 Metor，依次启动新版 Metor 和 Frontend。Metor 启动时执行自身 Flyway 检查。业务验收通过后恢复入口，并记录本次归档摘要和实际镜像 ID。

   ```bash
   python3 "$ICP_STACK" --env-file "$ICP_ENV" compose config --quiet
   python3 "$ICP_STACK" --env-file "$ICP_ENV" compose stop frontend metor
   python3 "$ICP_STACK" --env-file "$ICP_ENV" compose up -d --no-deps --wait metor
   python3 "$ICP_STACK" --env-file "$ICP_ENV" compose up -d --no-deps --wait frontend
   python3 "$ICP_STACK" --env-file "$ICP_ENV" compose ps
   ```

仅更新 Frontend 时，只导入前端 tar、修改 `FRONTEND_IMAGE`、重建 `frontend`。仅更新 Metor 时，只导入 Metor tar、修改 `METOR_IMAGE`，仍按上述顺序停止并启动这两个服务。

仅更新 AI Runtime 时，使用 `backup --keep-stopped`，修改 `AI_RUNTIME_IMAGE`，按第 7.3 节执行 `ai-migrate` 并依次恢复 `ai-runtime`、`metor`、`frontend`。SDK、公开信任或两端契约变化时，按对应升级说明一并更新受影响的服务与部署资产。只改运行配置或挂载时，用 `--force-recreate` 重建受影响服务。
