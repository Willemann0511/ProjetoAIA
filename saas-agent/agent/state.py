from typing import Annotated, Optional
from typing_extensions import TypedDict
from langchain_core.messages import BaseMessage
from langgraph.graph.message import add_messages


class SaasAgentState(TypedDict):
    """Estado compartilhado entre os nós do grafo LangGraph do Assistente de CS B2B."""

    messages: Annotated[list[BaseMessage], add_messages]

    # Dados operacionais da empresa e assinatura
    empresa_id: Optional[int]
    empresa_nome: Optional[str]
    assinatura_id: Optional[int]
    plano: Optional[str]
    status_assinatura: Optional[str]
    saldo_atual: Optional[int]
    creditos_solicitados: Optional[int]

    # Controle de execução e regras de negócio
    violacao_regra: Optional[str]
    status_operacao: Optional[str]
    iteracoes: int