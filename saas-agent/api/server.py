import os
from typing import Optional
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field
from langchain_core.messages import AIMessage, HumanMessage

from agent.graph import build_saas_graph, LLM_MODEL, MAX_ITERATIONS
from agent.tools import SAAS_API_BASE_URL

load_dotenv()

app = FastAPI(
    title="Assistente Operacional de Customer Success (CS B2B)",
    description="API REST para orquestração do agente LangChain + LangGraph de gestão de créditos de API.",
    version="0.1.0",
)

saas_graph = build_saas_graph()


class ExecucaoRequest(BaseModel):
    instrucao: str = Field(
        ...,
        min_length=3,
        description="Solicitação operacional em linguagem natural enviada pelo analista de CS.",
        examples=[
            "Consulte a assinatura da empresa Logística Sul e adicione 1500 créditos extras de API por ajuste operacional."
        ],
    )


class DadosOperacionais(BaseModel):
    empresa_id: Optional[int] = None
    empresa_nome: Optional[str] = None
    assinatura_id: Optional[int] = None
    plano: Optional[str] = None
    status_assinatura: Optional[str] = None
    saldo_atual: Optional[int] = None
    creditos_solicitados: Optional[int] = None


class ExecucaoResponse(BaseModel):
    status_operacao: str
    parecer_agente: str
    dados_operacionais: DadosOperacionais
    ferramentas_acionadas: list[str]
    iteracoes_executadas: int


@app.get("/health")
def health_check():
    return {
        "status": "ok",
        "modelo_llm": LLM_MODEL,
        "saas_api_base_url": SAAS_API_BASE_URL,
        "max_iteracoes": MAX_ITERATIONS,
    }


@app.post("/agent/executar", response_model=ExecucaoResponse)
def executar_agente(payload: ExecucaoRequest):
    if not os.getenv("GROQ_API_KEY"):
        raise HTTPException(
            status_code=500,
            detail="Variável de ambiente GROQ_API_KEY não configurada.",
        )

    estado_inicial = {
        "messages": [HumanMessage(content=payload.instrucao)],
        "empresa_id": None,
        "empresa_nome": None,
        "assinatura_id": None,
        "plano": None,
        "status_assinatura": None,
        "saldo_atual": None,
        "creditos_solicitados": None,
        "violacao_regra": None,
        "status_operacao": None,
        "iteracoes": 0,
    }

    try:
        resultado = saas_graph.invoke(
            estado_inicial,
            config={"recursion_limit": MAX_ITERATIONS * 3},
        )
    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail=f"Erro ao executar o grafo do agente: {str(exc)}",
        )

    mensagens = resultado.get("messages", [])

    # Extrair parecer final do agente
    parecer = ""
    for msg in reversed(mensagens):
        if isinstance(msg, AIMessage) and (msg.content or "").strip():
            parecer = msg.content.strip()
            break

    if not parecer:
        parecer = "Operação concluída sem parecer adicional."

    # Listar ferramentas acionadas ao longo da execução
    ferramentas: list[str] = []
    for msg in mensagens:
        if isinstance(msg, AIMessage) and getattr(msg, "tool_calls", None):
            for tc in msg.tool_calls:
                nome = tc.get("name", "tool")
                args = tc.get("args", {})
                ferramentas.append(f"{nome}({args})")

    return ExecucaoResponse(
        status_operacao=resultado.get("status_operacao") or "CONCLUIDO",
        parecer_agente=parecer,
        dados_operacionais=DadosOperacionais(
            empresa_id=resultado.get("empresa_id"),
            empresa_nome=resultado.get("empresa_nome"),
            assinatura_id=resultado.get("assinatura_id"),
            plano=resultado.get("plano"),
            status_assinatura=resultado.get("status_assinatura"),
            saldo_atual=resultado.get("saldo_atual"),
            creditos_solicitados=resultado.get("creditos_solicitados"),
        ),
        ferramentas_acionadas=ferramentas,
        iteracoes_executadas=resultado.get("iteracoes", 0),
    )