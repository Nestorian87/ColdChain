# ColdChain · Лабораторна робота №2

ColdChain фіксує відповідальне зберігання охолодженої партії, хеші телеметрії та розрахунок за перевезення. SQLite зберігає точні байти документів. Локальний оракул відтворює синтетичний CSV із ЛР1 і відправляє оцінки заглушки `stub-v1`. Контракти перевіряють час, права, commitment та порядок записів. Окремий клієнт звіряє агрегати з документами.

## Запуск у PowerShell

Потрібні Node.js 24.12.0, npm і Python 3.12. Для графіка встановіть Matplotlib, для тестів ЛР1 використайте зафіксовані Python-залежності, для аналізу встановіть Slither.

```powershell
npm.cmd ci
npm.cmd run compile
python -m pip install -r requirements.txt
python -m pip install slither-analyzer==0.11.6
npm.cmd test
npm.cmd run test:lr1
npm.cmd run coverage
npm.cmd run security
npm.cmd run shared
npm.cmd run gas
```

В одному терміналі запустіть локальний RPC.

```powershell
npm.cmd run node
```

В іншому розгорніть контракти й пройдіть локальні сценарії. `--fresh` зберігає попередній локальний маніфест під іменем із суфіксом `.previous` і виконує нове розгортання. Під час повторення на тому самому RPC можна продовжити поточний прогін, опустивши цей параметр.

```powershell
npm.cmd run deploy -- --fresh
npm.cmd run seed -- --mode normal
npm.cmd run scenario -- --mode normal
npm.cmd run scenario -- --mode penalty
npm.cmd run scenario -- --mode forecast_conflict
npm.cmd run scenario -- --mode challenge
npm.cmd run scenario -- --mode timeout
npm.cmd run scenario -- --mode cancelled
npm.cmd run scenario -- --mode missing_forecast
npm.cmd run scenario -- --mode low_coverage
npm.cmd run verify-integrity -- --mode penalty
npm.cmd run verify-integrity -- --mode penalty --mutate-byte
```

Позитивна перевірка відтворює всі 24 кроки root і повертає `INTEGRITY_OK`. Друга команда інвертує один біт копії доказу, повертає `INTEGRITY_MISMATCH` і завершується з кодом 1. Для власного підміненого файла передайте `--tampered <path>`. Ручний запуск оракула використовує ті самі контракти й ту саму базу.

```powershell
npm.cmd run scenario -- --mode normal --run manual --start-only
npm.cmd run oracle-stub -- --mode normal --run manual --score-bps 0
npm.cmd run scenario -- --mode normal --run manual
npm.cmd run verify-integrity -- --mode normal --run manual
```

`oracle-stub` також приймає `--id`, `--score-bps`, `--model-hash`, `--features-hash`, `--observed-until` для окремої відправки вже сформованого прогнозу. Канонічний feature manifest має бути у SQLite. `--run` створює окремий журнал і дозволяє розпочати нову угоду того самого типу. `--database` задає шлях SQLite, `--manifest` задає шлях маніфесту мережі. За замовчуванням робочі журнали, база й блокування запису зберігаються в `.coldchain/`.

```powershell
npm.cmd run pause-system
npm.cmd run pause-system -- --unpause
```

Команда керування паузою перевіряє квитанції трьох послідовних транзакцій. `challenge`, `timeout`, `withdraw` і `withdrawTo` залишаються доступними в ескроу. Деталі ролей, винятків і переходів є в [довідці контрактів](docs/contracts.md).

## Sepolia

Кроки, джерела налаштувань, потрібні баланси й очікувані результати кожної команди наведено в [інструкції Sepolia](docs/sepolia.md). Налаштування публічної мережі в поточному середовищі відсутні. Після підтвердження deployment транзакцій адреси з’являться у `shared/deployments/11155111.json`.

## Матеріали та інтеграція

- [Матеріали до звіту й скріншотів](docs/report-materials.md)
- [Функції, події, помилки та діаграми](docs/contracts.md)
- [Таблиця змін ЛР1 → ЛР2 та уточнення v1](docs/changes.md)
- [Безпека та розбір Slither](docs/security.md)
- [Перевірка оригінального ABI v1.0](docs/abi-compatibility.md)
- [Таблиця вимірювань газу](docs/results/gas-table.md), [CSV](docs/results/gas.csv), [JSON](docs/results/gas.json), [діаграма](docs/results/gas.png)
- [Інтерфейси, ABI, маніфести, формати та fixtures для ЛР3](shared/README.md)

[Оригінальний архів](docs/specification/ColdChain_LR2_Contract_v1/) розпаковано та звірено за контрольними сумами. Команда `npm.cmd run shared -- --abi-only` перевіряє реалізацію за архівом.
