import json
from unittest.mock import AsyncMock

import pytest
from openai.types.chat import ChatCompletionMessage

from app.modules.ai.client import AIClient
from app.modules.assistant.agent import NO_REPLY, AssistantAgent
from app.modules.assistant.tools import TOOLS, Tool, ToolContext
from tests.fakes import FakeMailer
from tests.unit.conftest import make_user


async def test_unexpected_tool_failure_propagates(
    session: AsyncMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Programming errors must not be disguised as recoverable model mistakes."""
    user = make_user()
    ai = AsyncMock(spec=AIClient)
    mailer = FakeMailer()
    agent = AssistantAgent(session, ai, mailer)
    context = ToolContext(session, user, ai, mailer)
    original = TOOLS["get_contact"]
    handler = AsyncMock(side_effect=RuntimeError("unexpected storage failure"))
    monkeypatch.setitem(
        TOOLS,
        original.name,
        Tool(original.name, original.description, original.params, handler),
    )
    arguments = json.dumps({"contact_id": str(user.id)})

    with pytest.raises(RuntimeError, match="unexpected storage failure"):
        await agent._run_tool(context, "get_contact", arguments)

    handler.assert_awaited_once()
    session.rollback.assert_not_awaited()


@pytest.mark.parametrize(
    "content",
    [None, "", "  \n", '{"reply": ""}', '{"reply": "  "}', "{}", '```json\n{"reply": ""}\n```'],
)
async def test_an_answer_that_stays_blank_is_replaced_with_a_notice(
    session: AsyncMock, content: str | None
) -> None:
    """The user must still see a reply."""
    ai = AsyncMock(spec=AIClient)
    ai.chat.return_value = ChatCompletionMessage(role="assistant", content=content)

    result = await AssistantAgent(session, ai, FakeMailer()).reply(
        [{"role": "user", "content": "do something harmful"}], user=make_user(), context=None
    )

    assert result.reply == NO_REPLY
    assert [call.kwargs["json_reply"] for call in ai.chat.call_args_list] == [True, False]


async def test_the_model_refusal_text_is_shown(session: AsyncMock) -> None:
    ai = AsyncMock(spec=AIClient)
    ai.chat.return_value = ChatCompletionMessage(
        role="assistant", content=None, refusal="I can't help with that."
    )

    result = await AssistantAgent(session, ai, FakeMailer()).reply(
        [{"role": "user", "content": "do something harmful"}], user=make_user(), context=None
    )

    assert result.reply == "I can't help with that."


async def test_a_blank_json_answer_is_retried_as_plain_text(session: AsyncMock) -> None:
    ai = AsyncMock(spec=AIClient)
    ai.chat.side_effect = [
        ChatCompletionMessage(role="assistant", content="    \n  "),
        ChatCompletionMessage(role="assistant", content="You have 3 open deals."),
    ]

    result = await AssistantAgent(session, ai, FakeMailer()).reply(
        [{"role": "user", "content": "how many open deals?"}], user=make_user(), context=None
    )

    assert result.reply == "You have 3 open deals."


async def test_earlier_answers_are_sent_back_as_json(session: AsyncMock) -> None:
    ai = AsyncMock(spec=AIClient)
    ai.chat.return_value = ChatCompletionMessage(role="assistant", content='{"reply": "Sure."}')
    history = [
        {"role": "user", "content": "hi"},
        {"role": "assistant", "content": "Hi! How can I help?"},
        {"role": "user", "content": "thanks"},
    ]

    await AssistantAgent(session, ai, FakeMailer()).reply(history, user=make_user(), context=None)

    sent = ai.chat.call_args.kwargs["messages"][1:]
    assert [message["content"] for message in sent] == [
        "hi",
        '{"reply": "Hi! How can I help?"}',
        "thanks",
    ]
