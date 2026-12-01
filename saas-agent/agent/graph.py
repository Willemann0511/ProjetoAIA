import os
import json
from typing import Literal
from dotenv import load_dotenv
from langchain_groq import ChatGroq
from langchain_core.messages import AIMessage, SystemMessage, ToolMessage
from langgraph.graph import StateGraph, START, END
from langgraph.prebuilt import ToolNode

from agent.state import SaasAgentState
from agent.prompts import SYSTEM_PROMPT
from agent.tools import SAAS_TOOLS, LIMITE_MAXIMO_CREDITOS

load_dotenv()

LLM_MODEL = os.getenv("LLM_MODEL", "openai/gpt-oss-120b")
MAX_ITERATIONS = int(os.getenv("AGENT_MAX_ITERATIONS", "10"))


def _get_llm_with_tools():
    llm = ChatGroq(
        model=LLM_MODEL,
        temperature=0,
    )
    return llm.bind_tools(SAAS_TOOLS)


def _extrair_dados_das_mensagens(state: SaasAgentState) -> dict:
    """Extrai e consolida dados estruturados das ToolMessages no histórico."""
    updates: dict = {}

    for msg in state.get("messages", []):
        if not isinstance(msg, ToolMessage):
            continue

        content = msg.content if isinstance(msg.content, str) else str(msg.content)

        if content.startswith("EMPRESAS_ENCONTRADAS:"):
            try:
                raw = content.split("EMPRESAS_ENCONTRADAS:", 1)[1].strip()
                empresas = json.loads(raw)
                if isinstance(empresas, list) and len(empresas) == 1:
                    emp = empresas[0]
                    updates["empresa_id"] = emp.get("id")
                    updates["empresa_nome"] = emp.get("nome_fantasia") or emp.get("nome")
            except Exception:
                pass

        elif content.startswith("ASSINATURA_ENCONTRADA:"):
            try:
                raw = content.split("ASSINATURA_ENCONTRADA:", 1)[1].strip()
                ass = json.loads(raw)
                if isinstance(ass, list) and ass:
                    ass = ass[0]
                if isinstance(ass, dict):
                    updates["assinatura_id"] = ass.get("id")
                    if ass.get("empresa_id"):
                        updates["empresa_id"] = ass.get("empresa_id")
                    updates["plano"] = ass.get("plano")
                    updates["status_assinatura"] = (ass.get("status") or "").upper()
                    saldo = ass.get("saldo_creditos_api")
                    if saldo is None:
                        saldo = ass.get("saldo_creditos")
                    if saldo is not None:
                        updates["saldo_atual"] = saldo
            except Exception:
                pass

        elif content.startswith("CREDITOS_INCLUIDOS_SUCESSO:"):
            try:
                raw = content.split("CREDITOS_INCLUIDOS_SUCESSO:", 1)[1].strip()
                res = json.loads(raw)
                if isinstance(res, dict):
                    updates["assinatura_id"] = res.get("id", updates.get("assinatura_id"))
                    saldo = res.get("saldo_creditos_api")
                    if saldo is None:
                        saldo = res.get("saldo_creditos")
                    if saldo is not None:
                        updates["saldo_atual"] = saldo
                    updates["status_operacao"] = "CREDITOS_INCLUIDOS"
            except Exception:
                pass

    return updates


# ==============================================================================
# Nós do Grafo LangGraph
# ==============================================================================

def reasoning_node(state: SaasAgentState) -> dict:
    iteracoes = state.get("iteracoes", 0) + 1

    if iteracoes > MAX_ITERATIONS:
        return {
            "iteracoes": iteracoes,
            "status_operacao": "LIMITE_ITERACOES_EXCEDIDO",
            "messages": [
                AIMessage(
                    content=(
                        "Operação interrompida: o agente atingiu o limite máximo de "
                        f"{MAX_ITERATIONS} iterações de raciocínio."
                    )
                )
            ],
        }

    llm = _get_llm_with_tools()
    mensagens = [SystemMessage(content=SYSTEM_PROMPT)] + list(state.get("messages", []))
    resposta = llm.invoke(mensagens)

    # Fallback para evitar resposta vazia quando não há tool_calls
    if not getattr(resposta, "tool_calls", None) and not (resposta.content or "").strip():
        violacao = state.get("violacao_regra")
        if violacao:
            resposta = AIMessage(content=f"Operação recusada: {violacao}")
        else:
            resposta = AIMessage(
                content="Solicitação processada. Confira os dados operacionais retornados."
            )

    return {
        "iteracoes": iteracoes,
        "messages": [resposta],
    }


def validate_rules_node(state: SaasAgentState) -> dict:
    """Sincroniza dados do histórico e valida regras de negócio antes de executar tools."""
    updates = _extrair_dados_das_mensagens(state)
    updates["violacao_regra"] = None

    estado_atual = {**state, **updates}
    messages = state.get("messages", [])
    ultima_msg = messages[-1] if messages else None

    if not isinstance(ultima_msg, AIMessage) or not getattr(ultima_msg, "tool_calls", None):
        return updates

    tool_messages_bloqueio = []
    violacao_encontrada = None

    for tc in ultima_msg.tool_calls:
        nome_tool = tc.get("name", "")
        args = tc.get("args", {}) or {}
        tool_call_id = tc.get("id", "call_bloqueada")

        if nome_tool in ("incluir_creditos", "incluír_creditos"):
            qtd = args.get("quantidade")
            if qtd is None:
                qtd = args.get("creditos", 0)
            updates["creditos_solicitados"] = qtd

            status_ass = (estado_atual.get("status_assinatura") or "").upper()

            if not status_ass:
                violacao_encontrada = (
                    "É obrigatório consultar a assinatura da empresa antes de incluir créditos."
                )
            elif status_ass != "ATIVA":
                violacao_encontrada = (
                    f"A assinatura ID {estado_atual.get('assinatura_id')} está com status "
                    f"'{status_ass}'. Créditos extras só podem ser concedidos para assinaturas ATIVAS."
                )
            elif not isinstance(qtd, int) or qtd <= 0:
                violacao_encontrada = (
                    "A quantidade de créditos deve ser um número inteiro maior que zero."
                )
            elif qtd > LIMITE_MAXIMO_CREDITOS:
                violacao_encontrada = (
                    f"A quantidade solicitada ({qtd} créditos) excede o teto operacional "
                    f"máximo permitido de {LIMITE_MAXIMO_CREDITOS} créditos por operação."
                )

            if violacao_encontrada:
                tool_messages_bloqueio.append(
                    ToolMessage(
                        tool_call_id=tool_call_id,
                        name=nome_tool,
                        content=f"BLOQUEIO_REGRA_NEGOCIO: {violacao_encontrada}",
                    )
                )

    if violacao_encontrada:
        updates["violacao_regra"] = violacao_encontrada
        updates["status_operacao"] = "RECUSADO_REGRA_NEGOCIO"
        updates["messages"] = tool_messages_bloqueio

    return updates


def final_response_node(state: SaasAgentState) -> dict:
    """Consolida o estado final e garante parecer textual ao analista."""
    updates = _extrair_dados_das_mensagens(state)
    estado_final = {**state, **updates}

    status_op = estado_final.get("status_operacao")
    if not status_op:
        if estado_final.get("violacao_regra"):
            status_op = "RECUSADO_REGRA_NEGOCIO"
        elif estado_final.get("assinatura_id") is not None:
            status_op = "CONSULTA_CONCLUIDA"
        else:
            status_op = "CONCLUIDO_SEM_ALTERACAO"
    updates["status_operacao"] = status_op

    messages = list(state.get("messages", []))
    ultima_ai = next(
        (m for m in reversed(messages) if isinstance(m, AIMessage) and (m.content or "").strip()),
        None,
    )

    if ultima_ai is None:
        motivo = estado_final.get("violacao_regra") or "Atendimento finalizado conforme regras operacionais."
        updates["messages"] = [AIMessage(content=motivo)]

    return updates


# ==============================================================================
# Roteamento Condicional e Construção do Grafo
# ==============================================================================

def route_after_reasoning(state: SaasAgentState) -> Literal["validate_rules", "final_response"]:
    if state.get("iteracoes", 0) > MAX_ITERATIONS:
        return "final_response"

    messages = state.get("messages", [])
    ultima_msg = messages[-1] if messages else None
    if isinstance(ultima_msg, AIMessage) and getattr(ultima_msg, "tool_calls", None):
        return "validate_rules"

    return "final_response"


def route_after_validation(state: SaasAgentState) -> Literal["reasoning", "execute_tools"]:
    if state.get("violacao_regra"):
        return "reasoning"
    return "execute_tools"


def build_saas_graph():
    workflow = StateGraph(SaasAgentState)

    workflow.add_node("reasoning", reasoning_node)
    workflow.add_node("validate_rules", validate_rules_node)
    workflow.add_node("execute_tools", ToolNode(SAAS_TOOLS))
    workflow.add_node("final_response", final_response_node)

    workflow.add_edge(START, "reasoning")
    workflow.add_conditional_edges(
        "reasoning",
        route_after_reasoning,
        {
            "validate_rules": "validate_rules",
            "final_response": "final_response",
        },
    )
    workflow.add_conditional_edges(
        "validate_rules",
        route_after_validation,
        {
            "reasoning": "reasoning",
            "execute_tools": "execute_tools",
        },
    )
    workflow.add_edge("execute_tools", "reasoning")
    workflow.add_edge("final_response", END)

    return workflow.compile()