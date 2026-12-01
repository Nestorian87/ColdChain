# Сумісність з оригінальним ABI ColdChain v1.0

Еталон — доданий `ColdChain_LR2_Contract_v1.zip` із SHA-256 `c16b3009175057b89437f8d4b353c69318fd8e1cb08189278e88d85351bb9420`. У [розпакованій копії](specification/ColdChain_LR2_Contract_v1/) перевірено всі шість контрольних сум. Текст `SPECIFICATION.md` збігається з раніше наданим Markdown. Оригінальну Solidity-декларацію перенесено у `shared/interfaces/ColdChainV1.sol` байт у байт.

`solc` 0.8.28 окремо компілює джерело з архіву. Перевірка порівнює його ABI й AST із JSON з архіву та артефактами Hardhat. Кожен запис порівнюється повністю за сигнатурою, включно з іменами, типами й порядком параметрів, вкладеним tuple, типом результату, `stateMutability`, `indexed` і `anonymous`. Порядок enum звіряється через AST, оскільки в ABI enum кодується числовим типом. Два інтеграційні тести додатково перевіряють декодування подій оригінальним ABI та нові геттери на реальних локальних контрактах.

| Контракт | Функції | Події | Custom errors | Збіг записів |
|---|---:|---:|---:|---:|
| BatchRegistry | 22 | 12 | 21 | 55/55 |
| ShipmentEscrow | 28 | 14 | 21 | 63/63 |
| TelemetryRegistry | 23 | 10 | 26 | 59/59 |
| **Разом** | **73** | **36** | **68** | **177/177** |

Типи й порядок полів `Terms`, `Batch`, `ShipmentAuthorization`, `Packet`, `ModelRecord`, `Evidence`, `Shipment` підтверджено. `ShipmentState` збережено як Funded=0, InTransit=1, Delivered=2, Proposed=3, Disputed=4, Settled=5, Cancelled=6. `DisputeSource` збережено як Automatic=0, PartyChallenge=1, Timeout=2.

## Виправлення розбіжностей

| Що виявлено у попередній реалізації | Виправлення та вплив на ЛР3 |
|---|---|
| Бракувало `specVersion()` і геттера `BatchRegistry.escrow()` | На всіх трьох контрактах доступна pure `specVersion()` зі значенням `1.0`. BatchRegistry повертає escrow або нуль до конфігурації. |
| Сигнатура або розміщення полів `ForecastSubmitted`, `PacketCommitted`, `ShipmentCreated` відрізнялося | `ForecastSubmitted` передає після shipmentId індексований modelHash, потім scoreBps. `PacketCommitted` індексує seq. `ShipmentCreated` індексує buyer. Індексатор читає нові логи за оригінальним ABI та адресами нового розгортання. |
| Декодовані поля `OracleReplaced` і `Cancelled` мали інші імена | Повернуто `previousOracle` і `buyerRefund`. Імена аргументів функцій та результати геттерів також приведено до оригінальних. |
| `UnauthorizedEscrow` та помилки без аргументів мали інші селектори | Повернуто `OnlyEscrow()`, `UnknownBatch(uint256)`, `UnknownShipment(uint256)`, `UnknownPacket(uint256,uint64)`, `InvalidSequence(uint64,uint64)` та повний набір спільних помилок. Споживачі можуть декодувати ID і позицію з оригінальним ABI. |
| Початкові незалежні інтерфейси мали імена з суфіксом `V1` | `shared/interfaces` містить оригінальні імена `IBatchRegistryV1`, `IShipmentEscrowV1`, `ITelemetryRegistryV1`. Файли `shared/abi/I*.json` зберігають усталені шляхи. |

## Свідомі доповнення та поведінкове уточнення

- `withdrawTo(address)` додає альтернативну платіжну адресу тільки для власного кредиту. Звичний `withdraw()` доступний з еталонного ABI. Клієнт ЛР3 може підключити додаткову дію через повний ABI ShipmentEscrow. `Withdrawn.account` і далі означає власника кредиту.
- `timeout(shipmentId)` у стані Proposed під паузою може застосувати вже запропонований розподіл із `challengeUntil + 604800`. До цього моменту повертається `TooEarly`. Поза паузою для Proposed діє `finalize`. UI ЛР3 може показати аварійну дію за цими умовами. Сигнатури, стани й події залишилися еталонними.
- Повний ABI також містить конструктори, успадкований `supportsInterface(bytes4)` та помилку guard `ReentrancyGuardReentrantCall()` в ескроу. Еталонні записи залишаються доступними в кожній реалізації. Для інших раніше задокументованих поведінкових рішень див. [таблицю уточнень](changes.md).

```powershell
npm.cmd run compile
npm.cmd run shared -- --abi-only
```

Команда використовує розпакований оригінал за замовчуванням. Для іншої копії пакета передайте `--references <каталог_із_SHA256SUMS.json>`. Машинозчитуваний результат збережено в [abi-compatibility.json](results/abi-compatibility.json).
