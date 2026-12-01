import os
import json
from typing import Optional
import httpx
from dotenv import load_dotenv
from pydantic import BaseModel, Field, model_validator
from langchain_core.tools import tool

load_dotenv()

SAAS_API_BASE_URL = os.getenv("SAAS_API_BASE_URL", "http://localhost:8002").rstrip("/")
LIMITE_MAXIMO_CREDITOS = 3000
HTTP_TIMEOUT = 10.0


# ==============================================================================
# Schemas Pydantic de Entrada das Ferramentas
# ==============================================================================

class BuscarEmpresaInput(BaseModel):
    nome: str = Field(
        ...,
        min_length=1,
        description="Nome fantasia (ou parte do nome) da empresa cliente a ser buscada.",
    )


class ConsultarAssinaturaInput(BaseModel):
    empresa_id: int = Field(
        ...,
        gt=0,
        description="ID numérico da empresa obtido na consulta de empresas.",
    )


class IncluirCreditosInput(BaseModel):
    assinatura_id: int = Field(
        ...,
        gt=0,
        description="ID numérico da assinatura ativa que receberá os créditos extras.",
    )
    quantidade: Optional[int] = Field(
        default=None,
        description="Quantidade de créditos extras de API a incluir (entre 1 e 3000).",
    )
    creditos: Optional[int] = Field(
        default=None,
        description="Sinônimo opcional para quantidade de créditos extras.",
    )
    motivo: str = Field(
        default="Ajuste operacional via Assistente de CS",
        description="Justificativa operacional da concessão de créditos extras.",
    )

    @model_validator(mode="after")
    def unificar_quantidade(self) -> "IncluirCreditosInput":
        valor = self.quantidade if self.quantidade is not None else self.creditos
        if valor is None:
            raise ValueError("É obrigatório informar 'quantidade' (ou 'creditos').")
        self.quantidade = valor
        self.creditos = valor
        return self


# ==============================================================================
# Implementação das Ferramentas HTTP
# ==============================================================================

def _executar_inclusao_creditos(assinatura_id: int, quantidade: int, motivo: str) -> str:
    if quantidade <= 0:
        return (
            "ERRO_REGRA_NEGOCIO: A quantidade de créditos deve ser maior que zero."
        )
    if quantidade > LIMITE_MAXIMO_CREDITOS:
        return (
            f"ERRO_REGRA_NEGOCIO: A quantidade solicitada ({quantidade}) excede o "
            f"limite máximo permitido de {LIMITE_MAXIMO_CREDITOS} créditos por operação."
        )

    url = f"{SAAS_API_BASE_URL}/assinaturas/{assinatura_id}/creditos"
    payload = {
        "quantidade": quantidade,
        "motivo": motivo,
    }

    try:
        with httpx.Client(timeout=HTTP_TIMEOUT) as client:
            response = client.post(url, json=payload)

        if response.status_code in (200, 201):
            dados = response.json()
            return f"CREDITOS_INCLUIDOS_SUCESSO: {json.dumps(dados, ensure_ascii=False)}"
        if response.status_code == 404:
            return f"ERRO_HTTP_404: Assinatura ID {assinatura_id} não encontrada."
        if response.status_code in (400, 422):
            return f"ERRO_VALIDACAO_API ({response.status_code}): {response.text}"
        return f"ERRO_API_SAAS ({response.status_code}): {response.text}"

    except httpx.ConnectError:
        return f"ERRO_CONEXAO: Não foi possível conectar à API SaaS em {SAAS_API_BASE_URL}."
    except httpx.TimeoutException:
        return "ERRO_TIMEOUT: Tempo limite excedido ao incluir créditos na API SaaS."
    except Exception as exc:
        return f"ERRO_INESPERADO: {str(exc)}"


@tool("buscar_empresa", args_schema=BuscarEmpresaInput)
def buscar_empresa(nome: str) -> str:
    """Busca empresas clientes na API SaaS pelo nome fantasia."""
    url = f"{SAAS_API_BASE_URL}/empresas"
    try:
        with httpx.Client(timeout=HTTP_TIMEOUT) as client:
            response = client.get(url, params={"nome": nome})

        if response.status_code == 200:
            dados = response.json()
            empresas = dados if isinstance(dados, list) else dados.get("items", [dados])
            empresas = [e for e in empresas if e]
            if not empresas:
                return f"NENHUMA_EMPRESA_ENCONTRADA: Nenhuma empresa corresponde a '{nome}'."
            return f"EMPRESAS_ENCONTRADAS: {json.dumps(empresas, ensure_ascii=False)}"

        if response.status_code == 404:
            return f"NENHUMA_EMPRESA_ENCONTRADA: Nenhuma empresa corresponde a '{nome}'."
        return f"ERRO_API_SAAS ({response.status_code}): {response.text}"

    except httpx.ConnectError:
        return f"ERRO_CONEXAO: Não foi possível conectar à API SaaS em {SAAS_API_BASE_URL}."
    except httpx.TimeoutException:
        return "ERRO_TIMEOUT: Tempo limite excedido ao consultar empresas na API SaaS."
    except Exception as exc:
        return f"ERRO_INESPERADO: {str(exc)}"


@tool("consultar_assinatura", args_schema=ConsultarAssinaturaInput)
def consultar_assinatura(empresa_id: int) -> str:
    """Consulta a assinatura, plano, status e saldo de créditos de API de uma empresa pelo empresa_id."""
    url = f"{SAAS_API_BASE_URL}/assinaturas/{empresa_id}"
    try:
        with httpx.Client(timeout=HTTP_TIMEOUT) as client:
            response = client.get(url)

        if response.status_code == 200:
            dados = response.json()
            return f"ASSINATURA_ENCONTRADA: {json.dumps(dados, ensure_ascii=False)}"
        if response.status_code == 404:
            return f"ASSINATURA_NAO_ENCONTRADA: Nenhuma assinatura encontrada para empresa_id={empresa_id}."
        return f"ERRO_API_SAAS ({response.status_code}): {response.text}"

    except httpx.ConnectError:
        return f"ERRO_CONEXAO: Não foi possível conectar à API SaaS em {SAAS_API_BASE_URL}."
    except httpx.TimeoutException:
        return "ERRO_TIMEOUT: Tempo limite excedido ao consultar assinatura na API SaaS."
    except Exception as exc:
        return f"ERRO_INESPERADO: {str(exc)}"


@tool("incluir_creditos", args_schema=IncluirCreditosInput)
def incluir_creditos(
    assinatura_id: int,
    quantidade: Optional[int] = None,
    creditos: Optional[int] = None,
    motivo: str = "Ajuste operacional via Assistente de CS",
) -> str:
    """Inclui créditos extras de API em uma assinatura ativa (máximo de 3.000 créditos por operação)."""
    qtd = quantidade if quantidade is not None else (creditos or 0)
    return _executar_inclusao_creditos(assinatura_id=assinatura_id, quantidade=qtd, motivo=motivo)


@tool("incluír_creditos", args_schema=IncluirCreditosInput)
def incluir_creditos_acentuado(
    assinatura_id: int,
    quantidade: Optional[int] = None,
    creditos: Optional[int] = None,
    motivo: str = "Ajuste operacional via Assistente de CS",
) -> str:
    """Alias de compatibilidade para incluir_creditos."""
    qtd = quantidade if quantidade is not None else (creditos or 0)
    return _executar_inclusao_creditos(assinatura_id=assinatura_id, quantidade=qtd, motivo=motivo)


SAAS_TOOLS = [
    buscar_empresa,
    consultar_assinatura,
    incluir_creditos,
    incluir_creditos_acentuado,
]