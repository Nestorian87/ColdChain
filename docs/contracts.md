# Контракти ColdChain

```mermaid
classDiagram
direction LR
class BatchRegistry {
  registerBatch()
  authorizeShipment()
  consumeShipmentAuthorization()
  proposeCustody()
  acceptCustody()
}
class ShipmentEscrow {
  createShipment()
  startShipment()
  markDelivered()
  proposeSettlement()
  challenge()
  finalize()
  resolveDispute()
  timeout()
  withdraw()
}
class TelemetryRegistry {
  registerModel()
  replaceOracle()
  commitPacket()
  submitForecast()
  closeTelemetry()
}
class SQLite {
  documents(hash, kind, bytes)
}
class OracleStub {
  replayCSV()
  buildCanonicalDocuments()
  commit()
}
BatchRegistry --> ShipmentEscrow : checks active custody
ShipmentEscrow --> BatchRegistry : consumes authorization and checks custody
ShipmentEscrow --> TelemetryRegistry : checks model and closed evidence
TelemetryRegistry --> ShipmentEscrow : checks state and terms
OracleStub --> SQLite : stores bytes
OracleStub --> TelemetryRegistry : sends commitments
```

```mermaid
stateDiagram-v2
  [*] --> Funded: createShipment and deposit
  Funded --> InTransit: startShipment by carrier in custody
  Funded --> Cancelled: timeout after startBy
  InTransit --> Delivered: markDelivered after 24 h
  InTransit --> Disputed: timeout after deadline + 48 h
  Delivered --> Disputed: timeout or automatic reason
  Delivered --> Proposed: proposeSettlement with buyer custody and closed proof
  Proposed --> Disputed: challenge before cutoff
  Proposed --> Settled: finalize after challenge window
  Proposed --> Settled: paused timeout after challenge window plus 7 days
  Disputed --> Settled: arbiter or timeout after 7 days
  Settled --> [*]
  Cancelled --> [*]
```

`withdraw` і `withdrawTo` зменшують доступний кредит адреси. Підсумкові суми конкретної угоди залишаються доступними в `getShipment`.

## BatchRegistry

| Функція | Доступ і ефект | Подія | Основні відмови |
|---|---|---|---|
| `configureEscrow` | Admin, один раз, перевіряє зворотну адресу | EscrowConfigured | ZeroAddress, InvalidConfiguration, AlreadyConfigured |
| `registerBatch` | Supplier, створює партію з поточним зберігачем | BatchRegistered | InvalidHash |
| `authorizeShipment` | Custodian, записує одноразову авторизацію за всіма Terms | ShipmentAuthorized | UnknownBatch, NotCustodian, ActiveShipmentExists, PendingCustodyExists, ZeroAddress, AuthorizationMismatch, InvalidHash |
| `revokeShipmentAuthorization` | Custodian неактивної партії, видаляє дозвіл | ShipmentAuthorizationRevoked | UnknownBatch, NotCustodian, ActiveShipmentExists |
| `consumeShipmentAuthorization` | Налаштований escrow, споживає точний дозвіл та очищає pending | ShipmentAuthorizationConsumed | OnlyEscrow(), UnknownBatch(uint256), AuthorizationMismatch |
| `proposeCustody` | Custodian, записує одержувача та поточний ID угоди | CustodyProposed | UnknownBatch, NotCustodian, ZeroAddress, InvalidCustodyTransfer |
| `acceptCustody` | Pending recipient, перевіряє актуальну угоду й змінює custodian | CustodyAccepted | UnknownBatch, NotRecipient, InvalidCustodyTransfer |
| `getBatch`, `getShipmentAuthorization`, `pendingCustody` | Усі, зчитують записи | — | UnknownBatch |

## TelemetryRegistry

| Функція | Доступ і ефект | Подія | Основні відмови |
|---|---|---|---|
| `registerModel` | Admin, одноразово реєструє версію та хеш маніфесту | ModelRegistered | InvalidHash, ModelAlreadyRegistered |
| `replaceOracle` | Admin, атомарно замінює чинного оракула | OracleReplaced, RoleRevoked, RoleGranted | ZeroAddress, ManagedOracleRole |
| `commitPacket` | Oracle, записує наступний пакет і SHA-256 root | PacketCommitted | UnknownShipment, InvalidState, AlreadyClosed, InvalidSequence, InvalidHash, InvalidBps, InvalidWindow, TooEarly |
| `submitForecast` | Oracle, один прогноз після перших 12 пакетів | ForecastSubmitted | UnknownShipment, InvalidState, AlreadyClosed, AlreadyForecasted, InvalidScore, InvalidHash, ModelNotRegistered, ModelMismatch, InvalidWindow, TooEarly, TooLate, MissingPacket |
| `closeTelemetry` | Oracle, перевіряє 24 пакети і фіксує доказ | TelemetryClosed | UnknownShipment, InvalidState, AlreadyClosed, MissingPacket, InvalidHash, PacketRootMismatch, InvalidWindow, InvalidBps |
| `getPacket`, `getEvidence`, `nextPacketSeq`, `packetsRoot` | Усі, читають комітменти угоди | — | UnknownShipment, UnknownPacket для getPacket |
| `getModel`, `oracle`, `escrow`, `ORACLE_ROLE` | Усі, читають модель та адресу | — | — |

Root починається після старту як `SHA256(UTF8("ColdChainPackets:v1") || uint256(chainId) || address(telemetry) || uint256(shipmentId))`. Крок додає байти `rootPrevious || packetHash || uint64(seq) || uint64(from) || uint64(to) || uint16(validBps)`. Числа задаються big-endian у фіксованій довжині. `proofHash` охоплює байти окремого маніфесту, а контракт звіряє `packetsRoot` з накопиченим значенням.

## ShipmentEscrow

| Функція | Доступ і ефект | Подія | Основні відмови |
|---|---|---|---|
| `configureTelemetry` | Admin, один раз перевіряє зворотне посилання | TelemetryConfigured | AlreadyConfigured, ZeroAddress, InvalidConfiguration |
| `createShipment` | Точний buyer, сума з Terms, активна прив’язка партії | ShipmentCreated, ShipmentAuthorizationConsumed у BatchRegistry | ZeroAddress, UnauthorizedParty, IncorrectDeposit, ActiveShipmentExists, InvalidTerms, InvalidConfiguration, помилки BatchRegistry |
| `startShipment` | Carrier у custody, до `startBy` включно | ShipmentStarted | InvalidState, UnauthorizedParty, TooLate, CustodyMismatch |
| `markDelivered` | Carrier, від 24 годин до кінця grace включно | Delivered | InvalidState, UnauthorizedParty, TooEarly, TooLate |
| `proposeSettlement` | Будь-хто, Delivered, buyer у custody і доказ закрито | SettlementProposed або Disputed | InvalidState, TooLate, CustodyMismatch, EvidenceNotClosed |
| `challenge` | Buyer / carrier, до `challengeUntil` строго | Disputed | InvalidState, UnauthorizedParty, InvalidHash, TooLate |
| `finalize` | Будь-хто, за `now >= challengeUntil` | Settled | InvalidState, TooEarly |
| `resolveDispute` | Arbiter до 7 діб строго, частка в bps | Settled | InvalidState, InvalidBps, TooLate |
| `timeout` | Будь-хто, вихід із Funded, InTransit, Delivered або Disputed за часом. У Proposed під паузою застосовує пропозицію від `challengeUntil + 604800`. | Cancelled, Disputed або Settled | InvalidState, TooEarly |
| `withdraw` | Власник агрегованого кредиту | Withdrawn | NothingToWithdraw, TransferFailed, ReentrancyGuardReentrantCall |
| `withdrawTo` | Власник агрегованого кредиту, надсилає весь власний кредит на ненульову платіжну адресу | Withdrawn із власником кредиту | ZeroAddress, NothingToWithdraw, TransferFailed, ReentrancyGuardReentrantCall |
| `getShipment` | Усі, стан, Terms і фінальні кредити | — | UnknownShipment |
| `credits`, `activeShipmentForBatch`, `totalLocked`, `totalCredits`, `batchRegistry`, `telemetry`, `ARBITER_ROLE` | Усі, фінансовий та конфігураційний стан | — | — |

Функції з аргументом ID угоди відхиляють невідому угоду через `UnknownShipment`. Автоматичні причини спору мають збережений пріоритет `LATE_DELIVERY`, `LOW_COVERAGE`, `LARGE_GAP`, `MISSING_FORECAST`, потім правило штрафу або `FORECAST_CONFLICT`. Для timeout використовується `SHIPMENT_TIMEOUT`. Усі ці коди хешуються через Keccak-256. Користувацьке оскарження використовує SHA-256 документа.

## Спільні повноваження

| Функція | Доступ | Подія | Помилка |
|---|---|---|---|
| `pause`, `unpause` | Default admin для конкретного контракту | Paused, Unpaused | AccessControlUnauthorizedAccount, EnforcedPause, ExpectedPause |
| `grantRole`, `revokeRole` | Адміністратор ролі | RoleGranted, RoleRevoked | AccessControlUnauthorizedAccount, ManagedOracleRole для ORACLE_ROLE |
| `renounceRole` | Власник ролі з підтвердженням своєї адреси | RoleRevoked | AccessControlBadConfirmation, ManagedOracleRole для ORACLE_ROLE |
| `specVersion`, `getRoleAdmin`, `hasRole`, `supportsInterface`, `paused`, `DEFAULT_ADMIN_ROLE` | Усі | — | — |

Більшість змін бізнес-стану припиняються з `EnforcedPause`. Доступні читання, ролі, одноразове налаштування, реєстрація моделі, заміна оракула, challenge, timeout, withdraw і withdrawTo. Точні сигнатури та `indexed` наведено у [спільних ABI](../shared/README.md).
