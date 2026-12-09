# 安装

仅用于全新 Linux AMD64 主机。已有安装请使用[运维指南](operations.md)的更新流程，保留原配置、数据库卷和授权目录。以下命令在具有 Docker 权限的 root 运维会话执行，可先用 sudo -i 进入。

## 1. 检查环境

```bash
uname -m
docker version
python3 --version
```

目标版本：架构 x86_64、Docker Engine 24.0.7、Python 3.8.10 或更高版本。部署脚本使用本包 deployment/bin/docker-compose-v2（固定 v2.33.0），无需安装 Python 依赖、另装 Python 3.12 或修改系统 docker-compose 1.25.0。后续操作统一通过 local-stack.py 执行。

准备足够的镜像、模型和业务数据空间，并确认时钟同步、DNS、客户访问入口和 Chat 模型服务网络。Docker 版本的最终兼容性以客户主机的镜像导入与运行检查为准。

## 2. 校验、解压、导入

在收到的归档所在目录，将下方文件名替换成实际发行包文件名。归档旁的 .sha256 必须与发行记录一致。

```bash
sha256sum -c icp-diag-linux-amd64.tar.gz.sha256
mkdir -m 0755 /opt/icp-diag
tar --no-same-owner -xzf icp-diag-linux-amd64.tar.gz --strip-components=1 -C /opt/icp-diag
cd /opt/icp-diag
sh deployment/scripts/import-images.sh .
./deployment/bin/docker-compose-v2 version
```

/opt/icp-diag 必须是新目录；已有安装使用更新流程。每条命令成功后再继续。脚本检查包内 SHA256SUMS、许可 SDK、模型与清单，导入后再检查镜像 ID 和架构。任一步失败即停止，不手工替换 tag 或跳过校验。缺少镜像时不会自动从公网拉取。

## 3. 准备目录与配置

```bash
python3 deployment/scripts/prepare-runtime.py
```

脚本自动选择本包镜像，填写目标主机路径，复用包内三项数据库密码与 JWT，生成完整 runtime/config/docker.env（0600）及 Embedding 清单；创建数据、日志、工作、备份目录并设置数值权限。完整模型已在 models/embedding，无需另传权重，运行时只读挂载。

Metor UID/GID 为 21001，AI 为 21002，共同许可组为 21000。脚本检查实际镜像账号和主机数值账号冲突；不得使用 chmod 777 或对整个安装目录递归改属主。SELinux 主机由运维落实相应挂载策略。

生成的 env 由脚本负责特殊字符转义，不通过 shell source 加载。已有镜像引用由 manifest 自动填写，不再手工替换默认 tag。

相同配置下可重复执行；已有不同配置、软链接或非空目录属主不符会拒绝覆盖。准备完成后人工修改过配置时，按更新流程维护，不重新运行脚本来重置已有安装。

前端默认绑定 `0.0.0.0:18180`，允许通过宿主机局域网 IP 访问；Metor 18080、AI 18092、MySQL 13306 仍仅绑定本机。需要变更端口时，启动前修改生成的私有 env，避免与已有服务冲突。航空业务 AI 在所有架构下默认开启；DAT 解密仅在 AMD64 默认开启。正式业务验收前完成模型服务与场景配置。

### 笔记本内存配置

在 16 GB Windows 笔记本上使用 WSL 2 部署时，执行 `prepare-runtime.py` 后，在生成的 `runtime/config/docker.env` 中加入 `ICP_MEMORY_PROFILE=laptop`。完成第 4 步授权初始化后，再按第 5 步启动。可在 Windows 的 `%UserProfile%\.wslconfig` 中将 `[wsl2]` 的 `memory` 设为 `7GB`、`swap` 设为 `1GB`。这些设置由各 WSL 2 发行版共享，执行 `wsl --shutdown` 后重新进入 WSL 生效。

| 服务 | 容器内存上限 | 服务配置 |
| --- | ---: | --- |
| Metor | 1536 MiB | JVM 初始堆 256 MiB，最大堆 1 GiB |
| AI Runtime | 2048 MiB | `OMP_NUM_THREADS` 与 `MKL_NUM_THREADS` 均为 `1` |
| MySQL | 768 MiB | InnoDB 缓冲池 128 MiB，`temptable_max_ram` 64 MiB |
| Frontend | 256 MiB | |
| `ai-migrate` | 512 MiB | 数据库迁移完成后退出 |

常驻容器的内存上限合计 4.5 GiB。此配置禁用各容器的 swap。若知识库索引的内存峰值仍高，可将 `runtime/config/embedding/docker.json` 中相应模型的 `batchSize` 从 `16` 改为 `4`，再通过 `local-stack.py compose up -d --no-deps --force-recreate --wait ai-runtime` 应用。已有安装切换或撤销此配置时，暂停业务，修改原 `docker.env` 中的配置项，再按服务启动顺序重建容器并沿用现有数据库卷及运行目录。

## 4. 初始化安装授权资料

确认本安装 Metor／AI 及其他初始化任务均未运行，确认真实稳定的 /etc/machine-id 可用，再执行：

```bash
python3 deployment/scripts/local-stack.py license-init
python3 deployment/scripts/local-stack.py license-init
```

首次应为 INITIALIZED，再次为 ALREADY_INITIALIZED。SDK 在固定镜像内断网生成安装身份、主密钥和两端初始时间记录；不要手写、复制其他安装的身份或删除 clock 重试。授权目录为 /opt/icp-diag/runtime/license，升级时整体保留。

若结果为 OUTCOME_UNKNOWN，停止写入后用同命令核对；已完成资料损坏或缺件时保留现场，联系实施人员按备份规程处理，不删除后重建。

## 5. 迁移与启动

首次启动时，Compose 自动准备宿主机航空诊断配置目录。Metor 使用内置默认 JSON；有现场定制时，按[航空诊断文件配置](business-config.md#航空诊断文件配置)放入需要覆盖的文件。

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

逐条确认成功后再继续。`ai-migrate` 在启动 AI Runtime 前执行一次 `alembic upgrade head`，将 `metor_ai` 的表结构升级到当前镜像要求的版本。迁移成功后任务退出，`--rm` 随后移除任务容器。Metor 在自身启动时用 Flyway 迁移 `metor_service`。MySQL 使用命名卷，修改 env 不会给已有 MySQL 用户改密，也不会重放初始化 SQL。

## 6. 访问与开通

全新空用户库的第一次有效登录会创建首管理员；由授权实施人员先通过受控入口完成，使用客户约定的强口令，再开放业务入口。没有默认客户密码。

局域网浏览器访问 `http://客户主机IP:18180/`，并在主机防火墙／云安全组中允许实际客户端来源访问此前端端口。也可使用 SSH 隧道，在操作电脑运行：

```bash
ssh -N -L 18180:127.0.0.1:18180 operator@customer-host
```

使用上述隧道时，浏览器打开 http://127.0.0.1:18180/。需要域名／TLS 时可配置反向代理，将入口转发至前端 18180 端口，并验证上传大小、长任务超时和下载。同宿主代理可使用 127.0.0.1:18180。不要直接开放数据库和 AI 管理端口。

后续状态检查、备份和更新按[运维指南](operations.md)执行。按[软件授权](license.md)取得申请并导入许可，再完成[业务配置](business-config.md)。健康检查通过不代表商业许可、Chat 服务或航空业务已经可用。
