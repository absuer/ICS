#!/usr/bin/env bash
# ===========================================================================
# 智能客服系统 (iCS) - Docker 部署脚本
# 目标服务器: 192.168.5.112
# ===========================================================================
set -euo pipefail

APP_NAME="intelligent-cs"
GIT_REPO="https://github.com/absuer/ICS.git"
DEPLOY_DIR="/opt/${APP_NAME}"

# --- 颜色输出 ---
RED='\033[0;31m'; GREEN='\033[0;32m'; YELLOW='\033[1;33m'; NC='\033[0m'
info()  { echo -e "${GREEN}[INFO]${NC}  $*"; }
warn()  { echo -e "${YELLOW}[WARN]${NC}  $*"; }
error() { echo -e "${RED}[ERROR]${NC} $*"; }

# --- 检查前置条件 ---
check_prerequisites() {
    info "检查前置条件..."

    if ! command -v docker &> /dev/null; then
        error "Docker 未安装，请先安装 Docker: https://docs.docker.com/engine/install/"
        exit 1
    fi

    if ! docker compose version &> /dev/null; then
        error "Docker Compose 未安装，请先安装: https://docs.docker.com/compose/install/"
        exit 1
    fi

    info "Docker $(docker --version | awk '{print $3}' | tr -d ',')"
    info "Docker Compose $(docker compose version --short)"
}

# --- 克隆/更新代码 ---
setup_code() {
    if [ -d "${DEPLOY_DIR}" ]; then
        info "目录 ${DEPLOY_DIR} 已存在，更新代码..."
        cd "${DEPLOY_DIR}"
        git pull origin master
    else
        info "克隆代码到 ${DEPLOY_DIR}..."
        git clone "${GIT_REPO}" "${DEPLOY_DIR}"
        cd "${DEPLOY_DIR}"
    fi
}

# --- 检查 .env 文件 ---
check_env() {
    if [ ! -f ".env" ]; then
        warn ".env 文件不存在，请先创建配置文件！"
        cat << 'EOF'
请创建 .env 文件，示例内容如下：

LLM_MODEL=Qwen3.5-122B-A
LLM_API_KEY=your-api-key
LLM_BASE_URL=http://192.168.5.112:1235/v1
LLM_ENABLE_THINKING=false
EMBEDDING_MODEL=bge-m3
EMBEDDING_BASE_URL=http://192.168.5.112:1236/v1
EMBEDDING_API_KEY=unused
CHROMA_HOST=192.168.5.112
CHROMA_PORT=8000
CHROMA_TOKEN=your-chroma-token
CHROMA_COLLECTION=enterprise_kb
RERANKER_MODE=remote
RERANKER_BASE_URL=http://192.168.5.112:1237/v1
RERANKER_API_KEY=unused
RERANKER_MODEL=bge-reranker-v2-m3

EOF
        exit 1
    fi
    info ".env 文件已就绪"
}

# --- 构建并启动 ---
deploy() {
    info "构建 Docker 镜像..."
    docker compose build --pull

    info "停止旧容器..."
    docker compose down --remove-orphans 2>/dev/null || true

    info "启动容器..."
    docker compose up -d

    info "等待服务就绪..."
    sleep 3

    if docker compose ps | grep -q "Up"; then
        info "部署成功！访问地址: http://192.168.5.112:8501"
    else
        error "容器启动失败，查看日志："
        docker compose logs --tail 50
        exit 1
    fi
}

# --- 主流程 ---
main() {
    case "${1:-deploy}" in
        deploy)
            check_prerequisites
            check_env
            deploy
            ;;
        pull)
            check_prerequisites
            setup_code
            check_env
            deploy
            ;;
        stop)
            info "停止容器..."
            cd "${DEPLOY_DIR}" 2>/dev/null || { error "部署目录不存在"; exit 1; }
            docker compose down
            info "已停止"
            ;;
        restart)
            cd "${DEPLOY_DIR}" 2>/dev/null || { error "部署目录不存在"; exit 1; }
            info "重启容器..."
            docker compose restart
            info "已重启"
            ;;
        logs)
            cd "${DEPLOY_DIR}" 2>/dev/null || { error "部署目录不存在"; exit 1; }
            docker compose logs -f --tail 100
            ;;
        status)
            cd "${DEPLOY_DIR}" 2>/dev/null || { error "部署目录不存在"; exit 1; }
            docker compose ps
            ;;
        *)
            echo "用法: $0 {deploy|pull|stop|restart|logs|status}"
            echo ""
            echo "  deploy    - 本地构建并启动 (默认)"
            echo "  pull      - 从 GitHub 拉取最新代码并重新部署"
            echo "  stop      - 停止容器"
            echo "  restart   - 重启容器"
            echo "  logs      - 查看日志"
            echo "  status    - 查看状态"
            exit 1
            ;;
    esac
}

main "$@"
