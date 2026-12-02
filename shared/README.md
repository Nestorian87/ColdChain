# Межа інтеграції з ЛР3

Беріть типи й enum з [`ColdChainV1.sol`](../src/shared/interfaces/ColdChainV1.sol), повні ABI розгорнутих контрактів з `abi/BatchRegistry.json`, `abi/TelemetryRegistry.json`, `abi/ShipmentEscrow.json`. Файли з префіксом `I` містять ABI декларацій і підходять для перевірки сумісності. ABI згенеровано Solidity 0.8.28. Скрипт порівнює функції, події, custom errors, типи, порядок tuple, `indexed` і mutability.

```powershell
npm.cmd run compile
npm.cmd run shared
python src/scripts/check-examples.py
npm.cmd run shared -- --abi-only --references docs/specification/ColdChain_LR2_Contract_v1
```

Команда за замовчуванням звіряє реалізацію з розпакованим оригінальним архівом. `--references` дозволяє вказати іншу копію пакета з `SHA256SUMS.json`. Усі 177 записів архівного ABI збігаються. Для еталонних Solidity-імпортів використовуйте `IBatchRegistryV1`, `ITelemetryRegistryV1` та `IShipmentEscrowV1`. Клієнт, який використовує `withdrawTo`, бере повний ABI ShipmentEscrow. [Звіт про сумісність](../docs/abi-compatibility.md)

- `deployments/31337.json` містить реальні квитанції минущого локального Hardhat RPC. Для нового процесу RPC створіть свій маніфест через deploy.
- `deployments/11155111.json` створюється командою deploy після подання транзакцій Sepolia. Схема маніфесту визначає поля прогресу, адреси, блоки, хеші й налаштування компілятора.
- `schemas/` описує пакети, метадані партії, feature manifest, proof manifest, модель, оскарження, маніфест та DTO прогнозу.
- `examples/` містить канонічні байти, 24 пакети, окремі маніфести й SHA-256. `expected.json` містить root для кожного префікса й очікуваний результат після підміни. Домен прикладів має демонстраційну адресу `0x1111…1111`.
- `fixtures/` містить історичні snapshot-и реального локального EVM для дев’яти станів. Великі числа збережено десятковими рядками. Поля `shipment.state` і `events[].args.source` відображають числовий ABI enum, перетворений на десятковий рядок JSON. Поле `state` містить назву для UI. `expectedError` описує відмову відповідної наступної дії в кожному стані.

Прогноз UI читає з `getEvidence` за `hasForecast`; умови та фінальний розподіл з `getShipment`; поточний залишок з `credits`. Для `Proposed` попередній розподіл відтворюється з `SettlementProposed`. Індексатор бере окремий deployment block з маніфесту для кожної адреси. Ключ події складається з chainId, contractAddress, transactionHash і logIndex, а blockHash використовується для зіставлення під час реорганізації.

- `withdrawTo(recipient)` із повного ABI ShipmentEscrow надсилає весь доступний кредит викликувача на ненульову платіжну адресу. Дія доступна під паузою. У події `Withdrawn` поле `account` містить власника кредиту. Якщо адреса відхиляє ETH, транзакція відкочується й кредит зберігається.
- Для `Proposed` поза паузою UI використовує `finalize` від `challengeUntil` включно. Якщо `paused()` повертає `true`, будь-хто може викликати `timeout(shipmentId)` від `challengeUntil + 604800` включно. Контракт застосовує розподіл із `SettlementProposed` і публікує `Settled`. Час для перевірки беріть з останнього блока.
