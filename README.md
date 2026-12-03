<!-- mcp-name: io.github.atomno-mcp/mcp-vet-assortment -->
# Ветеринарная сверка ассортимента

[![CI](https://github.com/atomno-mcp/mcp-vet-assortment/actions/workflows/ci.yml/badge.svg)](https://github.com/atomno-mcp/mcp-vet-assortment/actions/workflows/ci.yml) [![PyPI](https://img.shields.io/pypi/v/atomno-mcp-vet-assortment)](https://pypi.org/project/atomno-mcp-vet-assortment/)

Сверяет регистрационные номера с принятым выпуском реестров Россельхознадзора от 9 октября 2026 года. Используйте `vet` для ветеринарных лекарственных препаратов и `feed` для кормовых добавок.

## Подключение

1. Возьмите API-ключ с доступом к услуге в [кабинете Atomno API](https://cabinet.atomno-api.ru/account/).
2. Установите `uv`. Для Cursor добавьте конфигурацию в `.cursor/mcp.json`, для Claude Desktop — в `claude_desktop_config.json`. Подставьте свой ключ только в локальной конфигурации.

```json
{
  "mcpServers": {
    "vet-assortment": {
      "command": "uvx",
      "args": [
        "atomno-mcp-vet-assortment"
      ],
      "env": {
        "MCP_VET_ASSORTMENT_API_KEY": "ВАШ_API_КЛЮЧ"
      }
    }
  }
}
```

По умолчанию клиент использует MCP stdio и отправляет запросы на `https://cabinet.atomno-api.ru/vet-assortment/v1/query`.

| Переменная | Назначение |
| --- | --- |
| `MCP_VET_ASSORTMENT_API_KEY` | API-ключ с правом на эту услугу. |
| `MCP_VET_ASSORTMENT_BASE_URL` | Базовый адрес API. Для ключа Atomno Data задайте `https://cabinet.atomno-data.ru`. |
| `MCP_VET_ASSORTMENT_TIMEOUT` | Таймаут HTTP в секундах, по умолчанию 30, максимум 120. |
| `MCP_VET_ASSORTMENT_LOG_LEVEL` | Уровень журнала, по умолчанию `INFO`. |

Команда `uvx atomno-mcp-vet-assortment --help` показывает параметры запуска. Для подключения по HTTP используйте `--transport streamable-http`. Сетевые транспорты клиента доступны на loopback-интерфейсе машины. По умолчанию клиент слушает `127.0.0.1:8000` с MCP-путём `/mcp`.

## Инструменты

| Инструмент | Что делает |
| --- | --- |
| `check_veterinary_assortment` | Отправляет один запрос в API от имени вашего ключа. |
| `describe_contract` | Возвращает версии источников и лимиты без ключа и расхода квоты. |

### Пример запроса

```json
{
  "request": {
    "schema_version": "vet-delivery-request/v1",
    "source_version": "20261009",
    "assortment": [
      {
        "registry": "vet",
        "registration_number": "ВАШ РЕГИСТРАЦИОННЫЙ НОМЕР",
        "row_id": "строка-1"
      }
    ]
  }
}
```

Передавайте от 1 до 100 строк. Поля `registry` и `registration_number` обязательны. Номер, название, серия и форма вмещают до 2048 символов, идентификатор строки — до 128. Поля `name`, `series` и `form` сравниваются буквально и не исключают кандидатов. Ответ сохраняет все совпадения, неоднозначности, происхождение каждой записи и условия использования источников. Максимальный размер тела API-запроса — 65 536 байт в UTF-8.

В `describe_contract` указан встроенный выпуск по умолчанию. Для сверки по другому выпуску передайте его `source_version` в формате `YYYYMMDD`. Доступность выпуска определяет API. Список принятых выпусков запрашивайте через `list_sector_source_versions` для `vet-assortment` в общем удалённом MCP, если инструмент доступен по вашему ключу. Один вызов сверяет один выпуск.

## Доступ и квота

Запрос идёт по правам и квоте этой API-услуги. Одна учтённая операция списывает один запрос по правилам API. Клиент назначает новой операции UUIDv4 и не повторяет POST автоматически. Если нужно повторить ту же операцию, передайте тот же `idempotency_key` и тот же `request`. После ошибки отправки UUID указывается в сообщении MCP. Повторяйте операцию на том же API-хосте с тем же ключом доступа. Ошибка доступа, исчерпание квоты или недоступность API возвращаются как ошибка MCP.

Выдача описывает один выпуск. Текущий статус, применимость и правовой допуск продажи по нему не определяются. Срок, указанный в CSV, приводится как поле источника. Данные Galen в этот выпуск не входят.

Код клиента распространяется по [лицензии MIT](LICENSE). Условия использования данных передаются в поле `rights` ответа API.
