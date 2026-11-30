"""Sobe o painel web e abre o navegador quando o servidor estiver pronto.

Usado pelo `main.py` ao fim do pipeline: o painel mostra o resultado que acabou de
ser gravado. Garante o build do frontend (`web/dist`), escolhe uma porta livre se a
pedida estiver ocupada e roda o uvicorn em primeiro plano até Ctrl+C.
"""

from __future__ import annotations

import shutil
import socket
import subprocess
import threading
import time
import urllib.error
import urllib.request
import webbrowser

import uvicorn
from loguru import logger

from verificador.api.app import create_app
from verificador.config import PROJECT_ROOT, AppSettings

WEB_DIR = PROJECT_ROOT / "web"
HEALTH_TIMEOUT_S = 30.0


class PanelLauncher:
    """Prepara o frontend, sobe a API do painel e abre o navegador."""

    def __init__(self, settings: AppSettings, host: str = "127.0.0.1", port: int = 8000) -> None:
        """Guarda a configuração e o endereço desejado.

        Args:
            settings: Configuração usada pelo painel (a mesma da execução do pipeline).
            host: Interface onde o servidor escuta.
            port: Porta preferida; se estiver ocupada, usa a próxima livre.
        """
        self._settings = settings
        self._host = host
        self._port = port

    def run(self, open_browser: bool = True) -> int:
        """Sobe o painel e bloqueia até o servidor ser encerrado (Ctrl+C).

        Args:
            open_browser: Se True, abre o navegador assim que o painel responder.

        Returns:
            Código de saída (0 quando o servidor é encerrado normalmente).
        """
        if not self._ensure_frontend():
            logger.warning(
                "Frontend sem build: rode `cd web && npm install && npm run build`. "
                "A API sobe mesmo assim (documentação em /docs)."
            )
        port = self._free_port(self._port)
        url = f"http://{self._host}:{port}"
        target = url if (WEB_DIR / "dist" / "index.html").exists() else f"{url}/docs"

        if open_browser:
            threading.Thread(target=self._open_when_ready, args=(url, target), daemon=True).start()
        logger.success("Painel web em {target}  (Ctrl+C para encerrar)", target=target)
        # log_config=None: o uvicorn usa o logging padrão, que o loguru captura.
        uvicorn.run(
            create_app(self._settings),
            host=self._host,
            port=port,
            log_level="warning",
            log_config=None,
        )
        return 0

    # -- Etapas ------------------------------------------------------------------------

    @staticmethod
    def _ensure_frontend() -> bool:
        """Faz o build do React se `web/dist` ainda não existir.

        Returns:
            True se o build existir (ou tiver sido gerado agora).
        """
        if (WEB_DIR / "dist" / "index.html").exists():
            return True
        npm = shutil.which("npm")
        if npm is None:
            return False
        logger.info("Primeira execução do painel: gerando o build do frontend (npm)...")
        try:
            if not (WEB_DIR / "node_modules").exists():
                subprocess.run([npm, "install", "--no-audit", "--no-fund"], cwd=WEB_DIR, check=True)
            subprocess.run([npm, "run", "build"], cwd=WEB_DIR, check=True)
        except (subprocess.CalledProcessError, OSError):
            logger.opt(exception=True).error("Falha no build do frontend", event="web_build_failed")
            return False
        return (WEB_DIR / "dist" / "index.html").exists()

    def _free_port(self, preferred: int, attempts: int = 20) -> int:
        """Primeira porta livre a partir da preferida.

        Args:
            preferred: Porta pedida.
            attempts: Quantas portas seguintes testar.

        Returns:
            Porta livre (ou a preferida, se nenhuma das testadas estiver livre).
        """
        for port in range(preferred, preferred + attempts):
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
                if sock.connect_ex((self._host, port)) != 0:
                    if port != preferred:
                        logger.warning(
                            "Porta {preferred} ocupada; usando {port}.",
                            preferred=preferred,
                            port=port,
                        )
                    return port
        return preferred

    @staticmethod
    def _open_when_ready(base_url: str, target: str) -> None:
        """Espera a API responder e abre o navegador.

        Args:
            base_url: Endereço do servidor.
            target: Página aberta no navegador.
        """
        deadline = time.monotonic() + HEALTH_TIMEOUT_S
        while time.monotonic() < deadline:
            try:
                with urllib.request.urlopen(f"{base_url}/api/health", timeout=1) as response:
                    if response.status == 200:
                        webbrowser.open(target)
                        return
            except (urllib.error.URLError, OSError):
                pass
            time.sleep(0.3)
        logger.warning(
            "O painel não respondeu em {timeout:.0f}s; abra {target} manualmente.",
            timeout=HEALTH_TIMEOUT_S,
            target=target,
        )
