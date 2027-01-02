import json
from unittest.mock import MagicMock

import pytest
import requests
from starlette.datastructures import MutableHeaders

from vllm_router import utils


@pytest.mark.parametrize(
    "aliases,expected_result",
    (
        ("gpt-4:mistral-nemo-instruct-2407", {"gpt-4": "mistral-nemo-instruct-2407"}),
        (
            "gpt-4:mistral-nemo-instruct-2407,gpt-3.5:mistral-nemo-instruct-2407",
            {
                "gpt-4": "mistral-nemo-instruct-2407",
                "gpt-3.5": "mistral-nemo-instruct-2407",
            },
        ),
        (
            "gpt-4:deepseek-r1-distill-qwen-7b,mistral-7b-instruct:mistral-nemo-instruct-2407",
            {
                "gpt-4": "deepseek-r1-distill-qwen-7b",
                "mistral-7b-instruct": "mistral-nemo-instruct-2407",
            },
        ),
    ),
)
def test_parse_static_aliases_when_aliases_as_string_supplied_returns_dict(
    aliases: str, expected_result: dict
) -> None:
    assert utils.parse_static_aliases(aliases) == expected_result


def test_replace_model_in_request_body_replaces_model() -> None:
    model = "mistral-nemo-instruct-2407"
    result = json.loads(
        utils.replace_model_in_request_body(
            {
                "model": "gpt-4",
                "prompt": "Hello",
                "max_tokens": 10,
                "temperature": 0.7,
            },
            model,
        )
    )
    assert result["model"] == model


def test_update_content_length_modifies_content_length_header() -> None:
    request_mock = MagicMock(
        headers={"Content-Length": "100", "Content-Type": "application/json"}
    )
    request_body = json.dumps({"request_body": 1})
    utils.update_content_length(request_mock, request_body)
    assert request_mock._headers == MutableHeaders(
        {
            "Content-Length": str(len(request_body)),
            "Content-Type": "application/json",
        }
    )


def test_parse_comma_separated_args_when_comma_separated_list_supplied_returns_list_of_string() -> (
    None
):
    assert utils.parse_comma_separated_args("test1,test2,test3") == [
        "test1",
        "test2",
        "test3",
    ]


def test_get_test_payload_returns_values_for_known_types() -> None:
    for model_type in utils.ModelType:
        assert isinstance(utils.ModelType.get_test_payload(model_type.name), dict)


def test_get_test_payload_score_contains_required_fields() -> None:
    payload = utils.ModelType.get_test_payload(utils.ModelType.score.name)
    expected_payload = {"encoding_format": "float", "text_1": "Test", "text_2": "Test2"}
    assert expected_payload.items() <= payload.items()


def test_get_all_fields_returns_list_of_strings() -> None:
    fields = utils.ModelType.get_all_fields()
    assert isinstance(fields, list)
    assert isinstance(fields[0], str)


def test_is_model_healthy_when_requests_responds_with_status_code_200_returns_true(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    request_mock = MagicMock(return_value=MagicMock(status_code=200))
    monkeypatch.setattr("requests.post", request_mock)
    assert utils.is_model_healthy("http://localhost", "test", "chat") is True


def test_is_model_healthy_when_requests_raises_exception_returns_false(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    request_mock = MagicMock(side_effect=requests.exceptions.ReadTimeout)
    monkeypatch.setattr("requests.post", request_mock)
    assert utils.is_model_healthy("http://localhost", "test", "chat") is False


def test_is_model_healthy_when_requests_status_with_status_code_not_200_returns_false(
    monkeypatch: pytest.MonkeyPatch,
) -> None:

    # Mock an internal server error response
    mock_response = MagicMock(status_code=500)

    # Tell the mock to raise an HTTP Error when raise_for_status() is called
    mock_response.raise_for_status.side_effect = requests.exceptions.HTTPError

    request_mock = MagicMock(return_value=mock_response)
    monkeypatch.setattr("requests.post", request_mock)

    assert utils.is_model_healthy("http://localhost", "test", "chat") is False


def _mock_response(status_code: int = 200, text: str = "") -> MagicMock:
    resp = MagicMock(status_code=status_code, text=text)
    if status_code >= 400:
        resp.raise_for_status.side_effect = requests.exceptions.HTTPError(
            f"HTTP {status_code}"
        )
    else:
        resp.raise_for_status.return_value = None
    return resp


def test_is_model_healthy_when_read_timeout_and_running_metric_returns_true(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    metrics = (
        "# HELP vllm:num_requests_running Number of running requests.\n"
        "# TYPE vllm:num_requests_running gauge\n"
        'vllm:num_requests_running{model_name="test"} 2.0\n'
    )
    get_calls: list[str] = []

    def fake_get(url: str, timeout: float) -> MagicMock:
        get_calls.append(url)
        if url.endswith("/health"):
            return _mock_response(200)
        return _mock_response(200, metrics)

    monkeypatch.setattr(
        "requests.post", MagicMock(side_effect=requests.exceptions.ReadTimeout)
    )
    monkeypatch.setattr("requests.get", fake_get)

    assert utils.is_model_healthy("http://localhost:8000/", "test", "chat") is True
    assert get_calls == [
        "http://localhost:8000/health",
        "http://localhost:8000/metrics",
    ]


def test_is_model_healthy_when_read_timeout_and_waiting_metric_returns_true(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    metrics = (
        "# TYPE vllm:num_requests_waiting gauge\n"
        'vllm:num_requests_waiting{engine="0",model_name="test"} 3.0\n'
    )

    def fake_get(url: str, timeout: float) -> MagicMock:
        if url.endswith("/health"):
            return _mock_response(200)
        return _mock_response(200, metrics)

    monkeypatch.setattr(
        "requests.post", MagicMock(side_effect=requests.exceptions.ReadTimeout)
    )
    monkeypatch.setattr("requests.get", fake_get)

    assert utils.is_model_healthy("http://localhost:8000", "test", "chat") is True


def test_is_model_healthy_when_read_timeout_and_engine_idle_returns_false(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    metrics = (
        'vllm:num_requests_running{model_name="test"} 0.0\n'
        'vllm:num_requests_waiting{model_name="test"} 0.0\n'
    )

    def fake_get(url: str, timeout: float) -> MagicMock:
        if url.endswith("/health"):
            return _mock_response(200)
        return _mock_response(200, metrics)

    monkeypatch.setattr(
        "requests.post", MagicMock(side_effect=requests.exceptions.ReadTimeout)
    )
    monkeypatch.setattr("requests.get", fake_get)

    assert utils.is_model_healthy("http://localhost:8000", "test", "chat") is False


def test_is_model_healthy_when_read_timeout_and_health_500_returns_false(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    get_mock = MagicMock(return_value=_mock_response(500))
    monkeypatch.setattr(
        "requests.post", MagicMock(side_effect=requests.exceptions.ReadTimeout)
    )
    monkeypatch.setattr("requests.get", get_mock)

    assert utils.is_model_healthy("http://localhost:8000", "test", "chat") is False
    get_mock.assert_called_once()


def test_is_model_healthy_when_read_timeout_and_only_other_model_active_returns_false(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    metrics = 'vllm:num_requests_running{model_name="other-model"} 4.0\n'

    def fake_get(url: str, timeout: float) -> MagicMock:
        if url.endswith("/health"):
            return _mock_response(200)
        return _mock_response(200, metrics)

    monkeypatch.setattr(
        "requests.post", MagicMock(side_effect=requests.exceptions.ReadTimeout)
    )
    monkeypatch.setattr("requests.get", fake_get)

    assert utils.is_model_healthy("http://localhost:8000", "test", "chat") is False


@pytest.mark.parametrize("metrics_outcome", ["error", "malformed"])
def test_is_model_healthy_when_read_timeout_and_metrics_fail_or_malformed_returns_false(
    monkeypatch: pytest.MonkeyPatch,
    metrics_outcome: str,
) -> None:
    def fake_get(url: str, timeout: float) -> MagicMock:
        if url.endswith("/health"):
            return _mock_response(200)
        if metrics_outcome == "error":
            raise requests.exceptions.ConnectionError("metrics unavailable")
        return _mock_response(200, "not valid prometheus {{{")

    monkeypatch.setattr(
        "requests.post", MagicMock(side_effect=requests.exceptions.ReadTimeout)
    )
    monkeypatch.setattr("requests.get", fake_get)

    assert utils.is_model_healthy("http://localhost:8000", "test", "chat") is False


def test_is_model_healthy_when_connect_timeout_returns_false_without_probing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    get_mock = MagicMock()
    monkeypatch.setattr(
        "requests.post", MagicMock(side_effect=requests.exceptions.ConnectTimeout)
    )
    monkeypatch.setattr("requests.get", get_mock)

    assert utils.is_model_healthy("http://localhost:8000", "test", "chat") is False
    get_mock.assert_not_called()


def test_is_model_healthy_when_read_timeout_and_timeout_is_none_uses_default_probe_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    metrics = 'vllm:num_requests_running{model_name="test"} 1.0\n'
    get_calls: list[tuple[str, float | None]] = []

    def fake_get(url: str, timeout: float | None) -> MagicMock:
        get_calls.append((url, timeout))
        if url.endswith("/health"):
            return _mock_response(200)
        return _mock_response(200, metrics)

    monkeypatch.setattr(
        "requests.post", MagicMock(side_effect=requests.exceptions.ReadTimeout)
    )
    monkeypatch.setattr("requests.get", fake_get)

    assert (
        utils.is_model_healthy("http://localhost:8000", "test", "chat", timeout=None)
        is True
    )
    assert get_calls == [
        ("http://localhost:8000/health", 5.0),
        ("http://localhost:8000/metrics", 5.0),
    ]


@pytest.mark.parametrize(
    "exc",
    [RuntimeError("unexpected parser failure"), TypeError("bad metric payload")],
)
def test_is_model_healthy_when_read_timeout_and_unexpected_probe_error_returns_false(
    monkeypatch: pytest.MonkeyPatch,
    exc: Exception,
) -> None:
    def fake_get(url: str, timeout: float) -> MagicMock:
        if url.endswith("/health"):
            return _mock_response(200)
        return _mock_response(200, 'vllm:num_requests_running{model_name="test"} 1.0\n')

    monkeypatch.setattr(
        "requests.post", MagicMock(side_effect=requests.exceptions.ReadTimeout)
    )
    monkeypatch.setattr("requests.get", fake_get)
    monkeypatch.setattr(
        "vllm_router.utils.text_string_to_metric_families",
        MagicMock(side_effect=exc),
    )

    assert utils.is_model_healthy("http://localhost:8000", "test", "chat") is False
