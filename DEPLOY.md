# 智能客服系统 (iCS) - 部署指南

## 环境要求

| 依赖 | 版本 |
|------|------|
| Docker | >= 24.0 |
| Docker Compose | >= 2.0 |
| Git | 任意版本 |

## 架构概览

```
容器: intelligent-cs (Streamlit :8501)
         │
         ├── LLM        → 宿主机 192.168.5.112:1235 (Qwen3.5)
         ├── Embedding   → 宿主机 192.168.5.112:1236 (bge-m3)
         ├── ChromaDB    → 宿主机 192.168.5.112:8000
         └── Reranker    → 宿主机 192.168.5.112:1237
```

容器通过桥接网络访问宿主机上已运行的后端服务。

## 快速部署

### 1. 拉取代码

```bash
# HTTPS (公开仓库，无需认证)
git clone https://github.com/absuer/ICS.git ~/ICS
cd ~/ICS
```

> **如果需要推送回 GitHub**，有两种方式：
>
> **A. SSH Key (推荐)**
> ```bash
> ssh-keygen -t ed25519 -C "server@192.168.5.112" -f ~/.ssh/id_ed25519 -N ""
> cat ~/.ssh/id_ed25519.pub
> # 将公钥添加到: https://github.com/settings/ssh/new
> git remote set-url origin git@github.com:absuer/ICS.git
> ```
>
> **B. HTTPS + Token**
> ```bash
> git remote set-url origin https://<username>:<token>@github.com/absuer/ICS.git
> ```

### 2. 配置环境变量

```bash
cat > .env << 'EOF'
LLM_MODEL=Qwen3.5-122B-A
LLM_API_KEY=llama-tjr-20260316
LLM_BASE_URL=http://192.168.5.112:1235/v1
LLM_ENABLE_THINKING=false
EMBEDDING_MODEL=bge-m3
EMBEDDING_BASE_URL=http://192.168.5.112:1236/v1
EMBEDDING_API_KEY=unused
CHROMA_HOST=192.168.5.112
CHROMA_PORT=8000
CHROMA_TOKEN=chroma-tjr-20260316
CHROMA_COLLECTION=enterprise_kb
RERANKER_MODE=remote
RERANKER_BASE_URL=http://192.168.5.112:1237/v1
RERANKER_API_KEY=unused
RERANKER_MODEL=bge-reranker-v2-m3
EOF
```

### 3. 启动服务

```bash
chmod +x deploy.sh
./deploy.sh deploy
```

访问地址：**http://192.168.5.112:8501**

---

## deploy.sh 命令参考

| 命令 | 说明 |
|------|------|
| `./deploy.sh deploy` | 本地构建镜像并启动 (默认) |
| `./deploy.sh pull` | 从 GitHub 拉取最新代码并重新部署 |
| `./deploy.sh stop` | 停止容器 |
| `./deploy.sh restart` | 重启容器 |
| `./deploy.sh logs` | 查看实时日志 (Ctrl+C 退出) |
| `./deploy.sh status` | 查看容器运行状态 |

## 手动 Docker Compose 命令

```bash
# 构建并后台启动
docker compose up -d --build

# 查看日志
docker compose logs -f --tail 100

# 停止
docker compose down

# 重启
docker compose restart
```

## 故障排查

### 容器内无法访问宿主机服务

如果 LLM/Embedding/ChromaDB 连接失败，编辑 `docker-compose.yml`，取消 `network_mode: host` 注释：

```yaml
services:
  app:
    # ...
    network_mode: host  # 取消此行注释
```

然后重建容器：

```bash
docker compose down && docker compose up -d
```

### 端口被占用

```bash
# 查看占用 8501 端口的进程
ss -tlnp | grep 8501

# 修改 docker-compose.yml 中的端口映射，例如改为 8502
# "8502:8501"
```

### 查看容器日志

```bash
docker compose logs -f --tail 200
```

### 进入容器调试

```bash
docker compose exec app bash
```

### .env 文件未生效

确保 `.env` 文件在项目根目录，与 `docker-compose.yml` 同级：

```bash
ls -la .env
cat .env  # 确认内容正确
```

修改 `.env` 后需要重启容器：

```bash
docker compose restart
```

## 更新部署

当 GitHub 仓库有更新时：

```bash
cd ~/ICS
./deploy.sh pull
```

## 数据持久化

- 上传的文件：`./data/uploads/`（Docker 卷挂载）
- 应用日志：`./data/app.log`
- 向量数据库：存储在远程 ChromaDB (`192.168.5.112:8000`)，不依赖容器
