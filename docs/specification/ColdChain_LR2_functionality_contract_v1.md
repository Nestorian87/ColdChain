# Контракт функціональності ColdChain для лабораторної роботи 2

Версія специфікації: 1.0. Дата: 01.12.2026.

Цей документ визначає поведінку блокчейн-частини та межу інтеграції з лабораторною роботою 3. За ним можна паралельно реалізовувати контракти, ML-сервіс, оракул, API та інтерфейс. Це специфікація майбутньої реалізації: контракти, сервіс і розгортання цим документом не виконані.

Основа — наданий звіт ЛР 1 на 41 сторінку, методички ЛР 2–4 і репозиторій https://github.com/Nestorian87/ColdChain, перевірений на коміті `19920969caa0be83adcde3252e5289ece89471ad`. Три тести набору даних пройшли; запуск `ml/src/reproduce.py` у версіях залежностей зі звіту відтворив наведені результати. Це підтверджує первинний ML-експеримент, але не працездатність ще не реалізованої системи.

## 1 Межі робіт і порядок змін

| ЛР 2 надає | ЛР 3 реалізовує незалежно |
|---|---|
| Три контракти та ABI за цією специфікацією | Підготовку даних, baseline, LR і RF, підбір гіперпараметрів |
| Реєстрацію версій моделей та фіксацію прогнозів | Навчений pipeline, його SHA-256 і картку моделі |
| Запис хешів телеметрії, перевірки станів та ескроу | Валідацію сирих даних, ознаки, агрегати й збереження файлів |
| Заглушку оракула з тим самим протоколом викликів | Справжній worker із журналом, повторами та захистом від дублювання |
| Демонстраційне позаланцюгове сховище SQLite з точними байтами JSON | Прикладне сховище PostgreSQL, API та авторизацію доступу до файлів |
| Локальні fixtures, deployment manifest і приклади даних | Вебінтерфейс, гаманець, екрани прогнозу й аудиту |
| Тести, coverage, Slither, вимірювання газу, Sepolia | API-тести та наскрізні позитивний і негативний сценарії |

Зберігання лише довільного файлу на диску без БД або IPFS не вважається виконанням вимоги ЛР 2 до сховища. SQLite — спрощений адаптер ЛР 2; він має зберігати BLOB із точними байтами документа й індекс за хешем. Перехід на PostgreSQL у ЛР 3 не змінює формат документів, їхні хеші або ABI.

Документ і файл `ColdChain_v1_interfaces.sol` утворюють одну версію межі інтеграції. ABI, порядок полів структур, одиниці, події, алгоритми хешування та правила часу не змінюються непомітно. Несумісна зміна отримує нову версію, запис у таблиці змін і оновлені приклади для обох робіт. Поки реалізації немає, описані нижче доповнення є проєктними рішеннями цієї специфікації.

## 2 Предметна область та незмінні правила

Одна угода описує перевезення однієї партії охолодженого молока. Покупець резервує тестовий ETH як оплату перевізнику. Постачальник передає партію перевізнику, а після доставки перевізник передає її покупцю. Телеметрія — синтетичний CSV replay. Прогноз оцінює симуляційну мітку на 24-й годині за першими 12 годинами; він не є лабораторним висновком про безпечність продукту.

| Параметр | Значення або правило |
|---|---|
| Тривалість рейсу | 86 400 секунд |
| Момент прогнозу | `startedAt + 43 200` |
| Інтервал сирих вимірювань | 600 секунд, 144 позиції на рейс |
| Пакет телеметрії | 3 600 секунд, 6 позицій, усього 24 пакети |
| Період оскарження | 86 400 секунд після `proposeSettlement` |
| Запас до аварійного спору | 172 800 секунд після `Terms.deadline` |
| Строк арбітражу | 604 800 секунд після входу в `Disputed` |
| Резервний поділ після арбітражу | `floor(fee / 2)` перевізнику, решта покупцю |
| Температура в Terms | `int16`, десяті частки °C; 20 означає 2 °C |
| Суми ETH | Цілі wei; у JSON і API — десяткові рядки |
| Частки і score | Цілі bps, 0–10 000 |
| Час у контрактах і JSON | Цілі Unix seconds UTC, без мілісекунд |
| Ідентифікатори | On-chain IDs починаються з 1; 0 означає відсутність |
| Пакети / виміри | `packetSeq` 0–23; `sampleSeq` 0–143 |

За замовчуванням: 2–8 °C, допустима повнота 9000 bps, максимальний gap 1200 секунд, ліміт порушення 7200 секунд, штраф 3000 bps. Це параметри навчальної угоди. Поріг ризику належить конкретній моделі: попередній RF має 4250 bps, LR — 6250 bps. Заміна алгоритму не зберігає автоматично поріг RF.

## 3 Спільні структури

Точний порядок полів заданий у супровідному `.sol`. Його потрібно зберегти при генерації ABI.

`Terms`: `agreedFee:uint256`, `minTempDeciC:int16`, `maxTempDeciC:int16`, `breachLimitSeconds:uint32`, `penaltyBps:uint16`, `riskThresholdBps:uint16`, `minValidBps:uint16`, `sampleStepSeconds:uint32`, `maxGapSeconds:uint32`, `startBy:uint64`, `deadline:uint64`, `modelHash:bytes32`.

`Batch`: `supplier:address`, `custodian:address`, `metadataHash:bytes32`. Ідентифікатор повертається окремо та міститься в подіях.

`Shipment`: `batchId`, `buyer`, `carrier`, `fee`, `state`, `terms`, `startedAt`, `deliveredAt`, `challengeUntil`, `disputedAt`, `buyerCredit`, `carrierCredit`. Останні два поля — незмінний підсумок розподілу конкретної угоди після завершення, а не залишок, доступний до виведення. Залишок читається через `credits(address)` і може об'єднувати кілька угод.

`Evidence`: `proofHash`, `modelHash`, `featuresHash`, `scoreBps`, `validBps`, `breachSeconds`, `maxGapSeconds`, `observedUntil`, `from`, `to`, `closed`, `hasForecast`, `packetsRoot`.

`Packet`: `packetHash`, `from`, `to`, `validBps`. Ключами є shipmentId і packetSeq.

`ModelRecord`: `manifestHash:bytes32`, `registeredAt:uint64`, `registered:bool`. Ключ — SHA-256 точних байтів файлу pipeline. Назва «rf-v1» належить маніфесту і не замінює криптографічний ідентифікатор.

`ShipmentAuthorization`: `buyer:address`, `carrier:address`, `termsHash:bytes32`, `exists:bool`.

## 4 Ролі та адміністрування

| Повноваження | Правило |
|---|---|
| `DEFAULT_ADMIN_ROLE` | Конфігурація, технічні ролі, pause/unpause, реєстрація моделей, заміна оракула |
| `SUPPLIER_ROLE` | Реєстрація партії у BatchRegistry |
| Поточний custodian | Авторизація майбутньої угоди, пропозиція передачі партії |
| Очікуваний recipient | Прийняття запропонованої передачі |
| buyer / carrier | Адреси конкретної угоди; не глобальні ролі всіх покупців і перевізників |
| `ORACLE_ROLE` | Лише технічні записи в TelemetryRegistry |
| `ARBITER_ROLE` | Розв'язання спору у ShipmentEscrow |

Назви ролей — `keccak256` відповідних ASCII-рядків, крім нульового `DEFAULT_ADMIN_ROLE`. Технічні ролі призначаються окремо в потрібному контракті. Адміністратор не має функції довільного вилучення депозиту.

`replaceOracle(newOracle)` виконує атомарну заміну: перевіряє ненульову відмінну адресу, відкликає стару роль, призначає нову та створює `OracleReplaced`. В один момент працює один оракул. Прямі зовнішні `grantRole`, `revokeRole`, `renounceRole` для `ORACLE_ROLE` мають відхилятися через `ManagedOracleRole`; внутрішня заміна дозволена. Для інших ролей діє стандартний AccessControl.

У кожного контракту є `paused()`, `pause()`, `unpause()` і стандартні події `Paused`/`Unpaused`. Зупинка всієї системи — скрипт адміністратора, що зупиняє всі три контракти й перевіряє receipts; три транзакції не називаються атомарною операцією. Читання, керування ролями та заміна оракула залишаються доступними.

Пауза блокує нові партії, авторизації, передачі зберігання, створення і рух угод, записи оракула, попередній розрахунок, finalize та рішення арбітра. `challenge`, `timeout` і `withdraw` дозволені під час паузи: сторона може оскаржити підозріле рішення, використати передбачений вихід після дедлайну та забрати вже нарахований кредит. Періоди часу під час паузи продовжують спливати.

Порядок майбутнього розгортання: `BatchRegistry(admin, supplier)` → `ShipmentEscrow(admin, arbiter, batchRegistry)` → `TelemetryRegistry(admin, oracle, escrow)` → `BatchRegistry.configureEscrow(escrow)` → `ShipmentEscrow.configureTelemetry(telemetry)`. Адреси перевіряються як ненульові; залежності мають код і зворотні посилання на очікувані контракти. До завершення конфігурації createShipment недоступна. Конструктори тут задають контракт розгортання; у Solidity interface вони не описуються.

## 5 BatchRegistry

| Функція | Доступ і поведінка |
|---|---|
| `configureEscrow(address)` | ADMIN, один раз, ненульовий контракт; потрібна для перевірки активної угоди й споживання авторизації |
| `registerBatch(bytes32) -> uint256` | SUPPLIER, hash != 0; supplier і custodian = caller |
| `authorizeShipment(id,buyer,carrier,termsHash)` | Custodian, немає активної угоди й pending custody; адреси ненульові та різні, hash != 0; зберігає або замінює дозвіл |
| `revokeShipmentAuthorization(id)` | Custodian, немає активної угоди; видаляє дозвіл |
| `consumeShipmentAuthorization(id,buyer,carrier,termsHash)` | Лише налаштований escrow, точний збіг; видаляє дозвіл та очищає pending custody; викликається тільки всередині createShipment |
| `proposeCustody(id,recipient)` | Custodian; recipient != 0 і != caller; застосовуються обмеження активної угоди нижче |
| `acceptCustody(id)` | Лише pending recipient; повторно перевіряє обмеження активної угоди; змінює custodian, очищає pending і неактивну авторизацію |
| `getBatch(id)` | Існуюча партія, інакше UnknownBatch |
| `getShipmentAuthorization(id)` | Існуюча партія; відсутність задається exists=false |
| `pendingCustody(id)` | Існуюча партія; 0 означає відсутність пропозиції |

Авторизація прив'язана до адрес покупця й перевізника та `termsHash = keccak256(abi.encode(terms))` з точним типом і порядком Terms. Це не SHA-256 файлу. Вона не дозволяє сторонньому покупцю заблокувати партію власною угодою. Успішна авторизація не резервує кошти і не створює угоду.

Обмеження передачі при активній угоді: у Funded дозволена лише передача перевізнику; в InTransit передачі заборонені; в Delivered дозволена лише передача від перевізника покупцю; у Proposed і Disputed передачі заблоковані до завершення угоди. Без активної угоди діє звичайна двостороння передача. Це перевіряється і при пропозиції, і при прийнятті, щоб стару пропозицію не можна було використати в новому стані.

Основні події: BatchRegistered, ShipmentAuthorized, ShipmentAuthorizationRevoked, ShipmentAuthorizationConsumed, CustodyProposed, CustodyAccepted, EscrowConfigured. Помилки: UnknownBatch, NotCustodian, NotRecipient, ZeroAddress, InvalidHash, AlreadyConfigured, InvalidConfiguration, ActiveShipmentExists, AuthorizationMismatch, InvalidCustodyTransfer, PendingCustodyExists.

## 6 TelemetryRegistry

### 6.1 Моделі та прогноз

| Функція | Доступ і поведінка |
|---|---|
| `registerModel(modelHash,manifestHash)` | ADMIN; обидва хеші ненульові; лише новий modelHash; запис незмінний, подія ModelRegistered |
| `getModel(modelHash)` | Повертає запис з registered=false, якщо версії немає |
| `oracle()` / `replaceOracle(address)` | Читання поточної адреси / керована заміна адміністратором |
| `submitForecast(id,scoreBps,modelHash,featuresHash,observedUntil)` | ORACLE; умови нижче; один прогноз; подія ForecastSubmitted |

Передумови submitForecast:

1. Угода існує, стан InTransit, Evidence не закритий.
2. `scoreBps <= 10000`, featuresHash != 0, модель зареєстрована і дорівнює незмінному Terms.modelHash.
3. `observedUntil == startedAt + 43200`, поточний час не раніше observedUntil і раніше `startedAt + 86400`.
4. Уже записано пакети 0–11. Пізні пакети не включаються у featuresHash.
5. hasForecast=false. Після запису встановлюється true, навіть якщо scoreBps=0.

Оракул ЛР 3 до виклику перевіряє повноту першого вікна й gap. Якщо даних недостатньо, він фіксує причину поза ланцюгом і не відправляє вигаданий низький ризик. Контракт не може перевірити повноту сирого файлу лише за featuresHash: це явна межа довіри. Відсутність прогнозу далі призводить до спору.

### 6.2 Пакети та кінцевий доказ

`commitPacket(id,seq,packetHash,from,to,validBps)` доступний лише ORACLE в InTransit. Вимагає ненульовий hash, seq рівно наступному очікуваному 0–23, `from=startedAt+seq*3600`, `to=from+3600`, `to <= block.timestamp`, validBps<=10000 і closed=false. Зберігає Packet, оновлює nextPacketSeq та packetsRoot, створює PacketCommitted.

Неповні дані не означають пропущену транзакцію пакета. Для такого часового вікна створюється пакет із null у відповідних позиціях та реальною validBps. Це дозволяє закрити 24-годинний доказ із недостатньою повнотою і направити його у спір. Якщо пакета немає взагалі, closeTelemetry відхиляється; згодом діє timeout.

`closeTelemetry(id,proofHash,packetsRoot,breachSeconds,validBps,maxGapSeconds,from,to)` доступний лише ORACLE в InTransit або Delivered. Вимагає 24 пакети, closed=false, ненульовий proofHash, збіг переданого packetsRoot зі збереженим, `from=startedAt`, `to=startedAt+86400`, `to<=block.timestamp`, `breachSeconds<=86400`, `validBps<=10000`, `maxGapSeconds<=86400`. Допускає відсутній прогноз та низьку повноту; це валідний запис проблемного доказу, а не позитивне рішення. Зберігає підсумок, встановлює closed=true, створює TelemetryClosed. Повторний виклик заборонений.

Геттери: getEvidence(id), getPacket(id,seq), nextPacketSeq(id), packetsRoot(id), escrow(). До старту рейсу packetsRoot повертає bytes32(0). Невідома угода відхиляється; невідомий пакет дає UnknownPacket.

Основні помилки: UnknownShipment, UnknownPacket, InvalidSequence, InvalidWindow, InvalidHash, InvalidBps, InvalidScore, ModelNotRegistered, ModelAlreadyRegistered, ModelMismatch, AlreadyForecasted, AlreadyClosed, MissingPacket, PacketRootMismatch, InvalidState, TooEarly, TooLate, ZeroAddress, ManagedOracleRole.

### 6.3 Прив'язка всіх пакетів

Порядок побудови commitment однаковий у контракті та оракулі:

```text
root0 = SHA256(UTF8("ColdChainPackets:v1") || uint256(chainId) || address(telemetry) || uint256(shipmentId))
rootNext = SHA256(rootPrevious || packetHash || uint64(seq) || uint64(from) || uint64(to) || uint16(validBps))
```

Цілі кодуються у big-endian фіксованої довжини: uint256 — 32 байти, uint64 — 8, uint16 — 2; address — 20, хеш — 32. Роздільників і текстового `0x` у хешованих байтах немає. Це відповідає `abi.encodePacked` із явно приведеними типами. Початковий root обчислюється при першому пакеті; геттер до першого пакета повертає root0 для існуючої активованої угоди.

proofHash є SHA-256 окремого маніфесту з точними посиланнями на 24 пакети та packetsRoot. Контракт перевіряє узгодженість root, але не відкриває manifest у SQLite/PostgreSQL і не доводить правдивість агрегатів. Зловмисний оракул залишається загрозою; її обмежують незмінний прогноз, роль, pause, заміна ключа та оскарження.

## 7 ShipmentEscrow

### 7.1 Стани та переходи

Числовий порядок enum фіксований: Funded=0, InTransit=1, Delivered=2, Proposed=3, Disputed=4, Settled=5, Cancelled=6. Окремий стан Created не додається. Неіснуюча угода перевіряється через існування запису, а не через нульовий enum.

| Функція | Дозволений попередній стан | Результат |
|---|---|---|
| createShipment | Угоди ще немає | Funded |
| startShipment | Funded | InTransit |
| markDelivered | InTransit | Delivered |
| proposeSettlement | Delivered | Proposed або Disputed |
| challenge | Proposed | Disputed |
| finalize | Proposed | Settled |
| resolveDispute | Disputed | Settled |
| timeout | Funded | Cancelled |
| timeout | InTransit або Delivered | Disputed |
| timeout | Disputed | Settled за резервним правилом |
| withdraw | Наявний кредит адреси | Стан угоди не змінює |

Інші переходи заборонені. Settled і Cancelled остаточні. timeout у Proposed відхиляється: для цього стану існує finalize.

### 7.2 Функції та межі часу

| Функція | Передумови та ефект |
|---|---|
| `configureTelemetry(address)` | ADMIN, один раз до першої угоди; ненульова адреса з кодом, telemetry.escrow() == address(this) |
| `createShipment(batchId,carrier,terms)` payable | Buyer=caller; конфігурація завершена, batch існує, активної угоди немає, msg.value==agreedFee>0; авторизація BatchRegistry точно збігається та споживається атомарно; нова угода Funded |
| `startShipment(id)` | Carrier=caller=custodian; Funded; now<=startBy; фіксує startedAt |
| `markDelivered(id)` | Carrier; InTransit; now>=startedAt+86400; now<=deadline+172800; фіксує deliveredAt |
| `proposeSettlement(id)` | Будь-хто; Delivered, buyer=custodian, closed=true, now<=deadline+172800; таблиця рішення нижче |
| `challenge(id,reasonHash)` | Buyer або carrier; Proposed; ненульовий hash; now<challengeUntil; фіксує disputedAt і причину |
| `finalize(id)` | Будь-хто; Proposed; now>=challengeUntil; одноразово нараховує credits |
| `resolveDispute(id,carrierBps)` | ARBITER; Disputed; bps<=10000; now<disputedAt+604800; нараховує credits |
| `timeout(id)` | Funded: now>startBy — повернення buyer; InTransit/Delivered: now>deadline+172800 — спір; Disputed: now>=disputedAt+604800 — резервний поділ |
| `withdraw()` | credits(caller)>0; checks-effects-interactions і nonReentrant; невдалий переказ відкочує виклик і зберігає кредит |

Terms перевіряються до прийняття угоди: minTemp<maxTemp; усі bps<=10000; minValidBps>0; breachLimitSeconds<=86400; sampleStepSeconds==600; 600<=maxGapSeconds<=86400 і кратність 600; startBy>=now; deadline>=startBy+86400; зареєстрований ненульовий modelHash. Buyer і carrier ненульові та різні. Розрахунок deadline+grace не повинен переповнювати часовий тип.

Геттери: getShipment(id), credits(account), activeShipmentForBatch(batchId), batchRegistry(), telemetry(), totalLocked(), totalCredits(). Відсутність активної угоди позначається 0. getShipment невідомого id відхиляється.

### 7.3 Таблиця автоматичного рішення

Рядки перевіряються зверху вниз. Перед ними виконуються умови доступності proposeSettlement.

| Умова | Результат |
|---|---|
| deliveredAt>Terms.deadline | Disputed, причина LATE_DELIVERY |
| validBps<Terms.minValidBps | Disputed, причина LOW_COVERAGE |
| maxGapSeconds>Terms.maxGapSeconds | Disputed, причина LARGE_GAP |
| hasForecast=false | Disputed, причина MISSING_FORECAST |
| breachSeconds<=Terms.breachLimitSeconds | Proposed: buyer=0, carrier=fee, незалежно від високого score |
| breachSeconds>limit і scoreBps>=riskThresholdBps | Proposed: buyer=penalty, carrier=fee-penalty |
| breachSeconds>limit і scoreBps<riskThresholdBps | Disputed, причина FORECAST_CONFLICT |

`penalty = floor(fee * penaltyBps / 10000)`. Для захисту множення використовується повноточний mulDiv або обґрунтоване обмеження fee з тестами. У Proposed суми лише попередні; доступного credits ще немає. challengeUntil=момент proposeSettlement+86400.

Автоматичний reasonHash — `keccak256(UTF8(code))`, де code рівно один із наведених великими літерами кодів. Для timeout активного рейсу code=SHIPMENT_TIMEOUT. Для користувацького challenge reasonHash — SHA-256 документа оскарження, а не код. Джерело спору розрізняє подія Disputed.

Арбітраж: carrierCredit=floor(fee*carrierBps/10000), buyerCredit=fee-carrierCredit. При резервному поділі непарний wei залишається buyer. Після нарахування повторне finalize/resolve/timeout не змінює credits. Прив'язка активної партії звільняється при Settled або Cancelled.

Основні помилки: UnknownShipment, InvalidState, UnauthorizedParty, InvalidTerms, IncorrectDeposit, ActiveShipmentExists, EvidenceNotClosed, CustodyMismatch, TooEarly, TooLate, InvalidBps, InvalidHash, TransferFailed, NothingToWithdraw, AlreadyConfigured, InvalidConfiguration. Для перевірки ролей використовується стандартна AccessControlUnauthorizedAccount.

### 7.4 Фінансові інваріанти

1. У незавершеної угоди депозит зберігається в lockedTotal і недоступний для withdraw.
2. Після завершення buyerCredit+carrierCredit==fee; до завершення поля підсумкового розподілу дорівнюють нулю.
3. Загальні невиведені зобов'язання дорівнюють totalLocked+totalCredits і не перевищують ETH-баланс контракту. Примусово надісланий зайвий ETH не створює кредитів.
4. Один депозит розподіляється один раз; одна партія має не більше однієї активної угоди.
5. Невдалий withdraw одного одержувача не блокує розрахунок або виведення іншого.

## 8 Події для індексації та інтерфейсу

Точні типи, порядок та indexed-поля наведені в `.sol`. Наведені тут події обов'язкові, додаткові діагностичні події не замінюють їх.

| Контракт | Події та призначення |
|---|---|
| BatchRegistry | BatchRegistered; ShipmentAuthorized; ShipmentAuthorizationRevoked; ShipmentAuthorizationConsumed; CustodyProposed; CustodyAccepted; EscrowConfigured |
| TelemetryRegistry | ModelRegistered; PacketCommitted із часом, validBps і новим root; ForecastSubmitted із score, моделлю, featuresHash і observedUntil; TelemetryClosed із підсумком; OracleReplaced |
| ShipmentEscrow | ShipmentCreated з fee; ShipmentStarted; Delivered; SettlementProposed; Disputed із джерелом; Settled; Cancelled; Withdrawn; TelemetryConfigured |
| Усі | Стандартні RoleGranted, RoleRevoked, RoleAdminChanged, Paused, Unpaused |

DisputeSource: Automatic=0, PartyChallenge=1, Timeout=2. При вході в Disputed подія містить reasonHash, source і disputedAt. При резервному завершенні створюється Settled. При скасуванні — Cancelled з величиною повернення.

Історія аудиту ЛР 3 читається з on-chain подій, починаючи з deployment block кожного контракту. Запис у БД є перебудовуваним індексом. Однозначний ключ події: `(chainId, contractAddress, transactionHash, logIndex)`; blockHash потрібний для виявлення реорганізацій. UI показує receipt і кількість підтверджень окремо від консенсусної фіналізації.

## 9 Позаланцюгові формати та хешування

### 9.1 Канонічні байти

Версія схеми — `coldchain-v1`. Для хешованих JSON використовуються лише ASCII-ключі й рядки, null, bool, масиви, об'єкти та цілі числа в діапазоні безпечних цілих JavaScript. Ключі об'єктів сортуються рекурсивно лексикографічно, пробілів і фінального переносу рядка немає, кодування UTF-8. Значення NaN/Infinity і числа з дробовою частиною заборонені. Великий uint256, wei та decimal-текст подаються рядками без початкових нулів. Хеші — `0x` і 64 малі hex-символи; адреси в хешованих документах — малі hex-символи.

Температура сирого JSON зберігається в міліградусах (`temperatureMilliC`), вологість — у сотих частках відсотка (`humidityCentiPct`); це зберігає більше точності, ніж температурні пороги Terms у десятих °C. CSV конвертується через Decimal із правилом ROUND_HALF_UP, яке застосовується до точного десяткового запису CSV. Неокруглений CSV зберігається як джерело. ML ЛР 3 навчається та виконує inference на однаково нормалізованих значеннях; метрики початкового CSV-експерименту не видаються за результати нового pipeline без перевірки.

Для Python еквівалентом після валідації є `json.dumps(obj, sort_keys=True, separators=(',', ':'), ensure_ascii=True, allow_nan=False).encode('utf-8')`. Для JavaScript потрібне рекурсивне сортування ключів перед JSON.stringify. Pretty-print файл є іншим набором байтів і має інший SHA-256.

### 9.2 Пакет

Семантичний приклад; перед хешуванням об'єкт канонізується:

```json
{
  "schemaVersion": "coldchain-v1",
  "kind": "telemetry-packet",
  "chainId": 31337,
  "telemetryRegistry": "0x1111111111111111111111111111111111111111",
  "shipmentId": "1",
  "packetSeq": 0,
  "from": 1800000000,
  "to": 1800003600,
  "samples": [
    {"sampleSeq": 0, "timestamp": 1800000000, "temperatureMilliC": 4500, "humidityCentiPct": 7300, "quality": "valid"},
    {"sampleSeq": 1, "timestamp": 1800000600, "temperatureMilliC": null, "humidityCentiPct": 7310, "quality": "missing"},
    {"sampleSeq": 2, "timestamp": 1800001200, "temperatureMilliC": 4600, "humidityCentiPct": 7280, "quality": "valid"},
    {"sampleSeq": 3, "timestamp": 1800001800, "temperatureMilliC": 4500, "humidityCentiPct": 7300, "quality": "valid"},
    {"sampleSeq": 4, "timestamp": 1800002400, "temperatureMilliC": 4400, "humidityCentiPct": 7350, "quality": "valid"},
    {"sampleSeq": 5, "timestamp": 1800003000, "temperatureMilliC": 4500, "humidityCentiPct": null, "quality": "valid"}
  ]
}
```

Рівно шість позицій на годину, без повторів; вікна напіввідкриті `[from,to)`. Порядок samples — за sampleSeq. quality відображає валідність температури: valid/missing/invalid. Невалідну температуру зберігають як null, її вихідне значення залишається в сирому джерелі. Відсутність вологості сама собою не робить температуру невалідною. Канонічні пакети вже містять результат перевірки; worker має вміти відтворити його із сирого джерела.

`validBps=floor(validTemperaturePositions*10000/expectedPositions)`. Пакет прикладу має 8333 bps. Загальна validBps обчислюється з кількості позицій за весь рейс, а не середнім округлених погодинних validBps.

Порушення — 600 секунд на кожну валідну температуру поза включним діапазоном Terms.min/max. Пропущена або невалідна позиція не є нормальною температурою і не додає вигаданого часу порушення. maxGapSeconds — довжина найдовшого безперервного проміжку невалідних/відсутніх температурних позицій, включно з краями рейсу. Дві поспіль втрачені позиції дають 1200 секунд.

### 9.3 Прогнозні ознаки

Feature manifest містить schemaVersion, kind=forecast-input, chainId, telemetryRegistry, shipmentId, modelHash, metadataHash, observedUntil, список хешів пакетів 0–11, featureOrder і features. Для MVP metadata-документ містить initialAgeMicroHours — синтетичний початковий вік у мільйонних частках години для цього рейсу; initial_age_h отримується діленням на 1 000 000. Це перевірений за metadataHash вхід, а не ознака з outcome. Повторне перевезення з іншим початковим віком потребує нової партії й metadata; повторне використання старого початкового віку не є підтриманим ML-сценарієм v1. Порядок зафіксований:

```text
temp_mean, temp_max, temp_std, humidity_mean,
minutes_above8, degree_hours_above8, initial_age_h, missing_fraction
```

Для агрегатів з дробовою частиною використовуються десяткові рядки з шістьма знаками після крапки, ROUND_HALF_UP; відсутній агрегат — null. Worker перетворює їх на числові значення для pipeline, не робить повторного fit і не читає outcome-файл. Середні та std відтворюються на нормалізованих пакетних даних; temp_std — вибіркове стандартне відхилення з ddof=1. Ліміт 8 °C у names цих ознак є частиною ML-схеми v1 і не стає довільним Terms.maxTemp; інші температурні пороги угоди не змінюють потайки схему моделі.

featuresHash — SHA-256 точних байтів усього Feature manifest. scoreBps=`floor(p(class=1)*10000+0.5)`, із перевіркою 0<=p<=1. Порогове рішення визначає контракт через `scoreBps>=riskThresholdBps`. При оцінюванні інтегрованого pipeline слід перевіряти саме квантизований score, бо біля порога він може відрізнятися від порівняння float.

### 9.4 Кінцевий доказ і модель

Proof manifest містить schemaVersion, kind=telemetry-proof, chainId, telemetryRegistry, shipmentId, from, to, packetsRoot, 24 packetHashes у порядку packetSeq, breachSeconds, validBps, maxGapSeconds. proofHash — SHA-256 його канонічних байтів. Перевірка файлу: отримати байти зі сховища, обчислити SHA-256, порівняти з on-chain proofHash; потім перевірити вміст, root і посилання. Зміна одного байта має давати INTEGRITY_MISMATCH. Відсутній файл — DATA_UNAVAILABLE, а не «перевірка пройдена».

Model manifest містить schemaVersion, kind=model-manifest, modelVersion, modelHash, featureSchemaVersion, featureOrder, preprocessing, thresholdBps, trainingDataHash, splitHash, seed, versions, metrics і limitations. modelHash є SHA-256 точного файлу pipeline; manifestHash — SHA-256 канонічного маніфесту. Маніфест не містить власного manifestHash, щоб не утворювати циклічне самохешування. Зміна порога/схеми оформлюється новим релізом моделі та новим артефактом pipeline. Старі угоди зберігають старі Terms.

ЛР 2 використовує окремий JSON-артефакт заглушки з modelVersion=stub-v1 і явним limitations «не навчена модель». Його hash реєструється як тестовий. ЛР 3 реєструє справжню модель і створює нові угоди з її hash; змінити hash існуючої угоди не можна.

## 10 Межа оракула та сумісність ЛР 3

ЛР 2 постачає команду заглушки, що приймає shipmentId, scoreBps, modelHash, featuresHash та observedUntil і викликає submitForecast. Додаткові команди завантажують пакети та закривають доказ. ЛР 3 замінює джерело score і підготовку документів, зберігаючи ті самі виклики.

Очікувані статуси worker: waiting_for_window, waiting_for_packets, ready, submitting, submitted, confirmed, retry_pending, failed, skipped_insufficient_data. Лише тимчасові збої RPC повторюються автоматично. InvalidState, ModelMismatch, неправильні дані та інші бізнес-відмови не повторюються нескінченно. Після невідомого результату відправлення спочатку перевіряються transactionHash, receipt і on-chain стан, а вже потім вирішується, чи потрібен повтор.

Логічний ключ прогнозу — `(chainId, telemetryRegistry, shipmentId, forecast-v1)`, пакета — той самий domain плюс packetSeq. Унікальний запис черги і перевірка hasForecast/nextPacketSeq захищають від дублювання після перезапуску; тільки сподівання на exception повторної транзакції недостатньо. Worker зберігає checkpoint блоку, transactionHash та стан операції. Повна логіка надійності реалізовується в ЛР 3.

UI читає прогноз і версію з getEvidence, умови з getShipment, деталі й головні чинники — з перевірених позаланцюгових документів. `predict_proba` показується як оцінка ймовірності моделі, а не гарантована або відкалібрована впевненість. Хеш транзакції доступний з події. Виведення коштів — окрема дія після Settled/Cancelled.

Для незалежної розробки ЛР 2 має надати fixtures для normal, penalty, missing_forecast, low_coverage, forecast_conflict, challenge, cancelled, settled та already_withdrawn. До готовності контрактів ЛР 3 може використовувати mock adapter, що повертає ті самі структури, enum, події й помилки; його результати не позначаються як реальні on-chain транзакції.

### 10.1 Спільна обгортка прогнозу для API і worker

Це DTO межі інтеграції, а не вимога реалізувати сервер у ЛР 2:

```json
{
  "specVersion": "1.0",
  "chainId": 31337,
  "telemetryRegistry": "0x1111111111111111111111111111111111111111",
  "shipmentId": "1",
  "scoreBps": 6400,
  "modelHash": "0x2222222222222222222222222222222222222222222222222222222222222222",
  "featuresHash": "0x3333333333333333333333333333333333333333333333333333333333333333",
  "observedUntil": 1800043200,
  "status": "ready",
  "transactionHash": null,
  "explanationHash": null
}
```

Адреса і хеші в прикладі — заповнювачі, а не реальне розгортання. При confirmed transactionHash містить хеш успішної транзакції, який звіряється з receipt і подією. explanationHash може посилатися на позаланцюгове пояснення SHAP/LIME або важливість чинників і не є новим аргументом submitForecast. UI не надсилає власний score під виглядом оракула.

## 11 Артефакти передачі між роботами

| Артефакт | Мінімальний зміст |
|---|---|
| `shared/interfaces/ColdChainV1.sol` | Супровідний інтерфейс цієї специфікації, перевірений компілятором Solidity 0.8.28 |
| `shared/abi/*.json` | Уже надані ABI трьох інтерфейсів, згенеровані Solidity 0.8.28; після реалізації перевіряється сумісність ABI контрактів |
| `shared/deployments/<chainId>.json` | schemaVersion, chainId, specVersion, адреси, deploymentBlock окремо для кожного контракту, transactionHash, compiler version, optimizer settings |
| `shared/schemas/` | JSON Schema пакетів, Feature manifest, Proof manifest, Model manifest |
| `shared/examples/` | Повні канонічні файли, їхні SHA-256, root та очікуваний результат перевірки; позитивний і підмінений приклади |
| `shared/fixtures/` | Дані станів із попереднього розділу та назви очікуваних custom errors |
| `scripts/deploy`, `seed`, `scenario`, `oracle-stub`, `verify-integrity` | Окремі відтворювані команди з параметром мережі |
| `README.md` | Порядок запуску, архітектура, ролі, адреси Sepolia, верифікація, команди й відомі обмеження |

Великі числа в deployment manifest і API передаються рядками, адреси валідовані, усі три контракти належать одній chainId. `.env.example` містить лише імена налаштувань і безпечні приклади: RPC_URL, CHAIN_ID, ORACLE_PRIVATE_KEY, адреси трьох контрактів, DATABASE_URL, MODEL_PATH. Ключі не вносяться до shared-файлів, README або звіту. Пороги та строки UI читає з угоди/специфікації; значення середовища не можуть змінити on-chain Terms.

У супровідному пакеті надані специфікація, декларації Solidity й ABI інтерфейсів. Deployment manifest, fixtures, JSON Schema та перевірені приклади — очікувані результати майбутньої ЛР 2, а не вже реалізовані файли цього пакета. Початковий contracts/interfaces.sol з ЛР 1 потрібно узгодити з v1 або винести з compilation sources; одночасне змішування старих і нових визначень Terms/Evidence заборонене.

Реалізація ЛР 3 не прив'язується до каталогів Hardhat artifacts/cache: споживає лише shared. Повні шляхи розміщення можна змінювати без зміни ABI, але їх фіксують у README.

## 12 Сценарії приймання та докази готовності ЛР 2

Основний сценарій: зареєструвати модель заглушки → зареєструвати партію → custodian авторизує buyer, carrier і termsHash → buyer створює угоду з депозитом → supplier пропонує передачу carrier → carrier приймає і стартує → оракул записує перші 12 пакетів → надсилає прогноз → записує решту 12 пакетів і кінцевий доказ → carrier позначає доставку → передає партію buyer → будь-хто викликає proposeSettlement → після challenge window finalize → одержувачі окремо викликають withdraw. Для маршруту зі штрафом перевіряється точний поділ; для конфлікту — Disputed та арбітраж.

| Обов'язкове приймання | Критерій |
|---|---|
| Контракти | Не менше трьох, ролі, NatSpec усіх public/external функцій, custom errors, події кожної зміни |
| Тести | Не менше 35 змістовних модульних та інтеграційних тестів; час, ролі, негативні переходи, повтори, події |
| Покриття | Рядки І гілки не нижче 85%; таблиця загалом і по кожному основному контракту без прихованих виключень |
| Інваріанти | Збереження депозиту, одноразовість розподілу, одна активна угода, коректний withdraw |
| Сховище | Реальна БД або IPFS; оригінал проходить перевірку, змінений файл відхиляється |
| Безпека | Slither; пояснення кожного повідомлення; checklist reentrancy/access/precision/overflow/DoS/time/front-running |
| Газ | Усі state-changing функції, включно з керуванням і розгортанням; не менше двох виміряних оптимізацій до/після; стовпчикова діаграма |
| Вартість | Сума gasUsed повного сценарію × ціна газу; ETH і USD для двох цін газу; курс із датою та джерелом або явно умовний сценарний курс |
| Розгортання | Локальна мережа й Sepolia, верифікований код, реальні адреси й receipts |
| Заглушка | Працює з розгорнутими контрактами, використовує той самий ABI, що майбутній worker |
| Звіт | Таблиця змін від ЛР 1, методика, результати, діаграми, screenshots, джерела, самоперевірка |

Рекомендовані два додаткові завдання: фазинг із трьома інваріантами та CI з тестами, coverage і Slither. Це заплановані доповнення, не виконані пункти.

Локальна мережа дозволяє перемотувати час у тестах і сценаріях. Sepolia цього не дозволяє: скрипт зберігає shipmentId і прогрес та повертає waiting_for_window до настання реального строку. Повторний запуск продовжує угоду. Не можна називати повний Sepolia-сценарій завершеним за наявності лише deploy-транзакцій або потайки замінювати добові строки хвилинами. Локальні fixtures дозволяють паралельно розробляти ЛР 3, не чекаючи публічного рейсу.

До завершення ЛР 2 збираються машинозчитувані receipts, gasUsed, назви дій і параметри мережі. Це заготовка для експериментів ЛР 4, але один запуск не замінює серії щонайменше з п'яти повторів.

## 13 Уточнення відносно першої лабораторної

| Було у ЛР 1 | Зафіксовано у v1 | Причина |
|---|---|---|
| NFR-06: гілки >=80% | Рядки й гілки >=85% | Прямий поріг методички ЛР 2 |
| whenNotPaused без повного інтерфейсу | pause/unpause у трьох контрактах, явні винятки для challenge/timeout/withdraw | Аварійне керування і вихід користувачів |
| Відкликання ролі оракула | Атомарний replaceOracle і заборона обхідних операцій із цією роллю | Передбачувана заміна ключа |
| modelHash у Terms без реєстрації | registerModel та незмінний запис маніфесту в TelemetryRegistry | Потреба ЛР 3 без обов'язкового четвертого контракту |
| Відсутність прогнозу описано словами | hasForecast у Evidence | Нульовий score є валідним прогнозом |
| Заявлено включення всіх хешів у proof | packetsRoot і точний алгоритм, proofHash окремо | Перевірюваний склад пакетів і чесна межа довіри |
| Будь-який caller міг створити buyer-угоду для партії | Авторизація buyer/carrier/Terms з боку custodian | Захист від стороннього блокування партії |
| Передача зберігання не прив'язана до станів | Перевірка дозволеної передачі при propose та accept | Узгодженість фізичного й фінансового сценарію |
| Частина подій не містить даних для аудиту | Повні події прогнозу, доказу, конфігурації та скасування | Самостійна індексація ЛР 3 |
| Канонічний JSON без міжмовного правила float | Цілі/decimal-рядки й нормалізація одиниць | Однакові хеші в Python і JavaScript |
| README і docs виключені .gitignore | Прибрати виключення /README.md і /docs/; вести shared та документацію у git | Відтворюваний запуск і доступність матеріалів |

Звіту ЛР 1 також бракує підсумкової таблиці самоперевірки, явної ліцензії синтетичних даних і повідомлення про використання ШІ. Таблиця спільних вимог у наданому звіті відсутня; її повноту потрібно звірити з розділом 2 файлу тем, який у поточних вкладеннях відсутній. Розподіл внеску є на сторінці 37, але методичка просить його також на титулі. Це формальні доповнення звіту; вони не вимагають відкидати архітектуру.

Результати ЛР 1 залишаються чесним початковим експериментом: RF F1=0,5714, recall=0,7500; LR F1=0,7027, recall=0,8125. Не можна замінити RF на LR лише за вже переглянутим test і назвати новий вибір незалежно підтвердженим. У ЛР 3 фіксуються пошук на train/validation, довірчі інтервали, PR-AUC та новий фінальний holdout для нових рішень. ЛР 2 не залежить від досягнення цільових ML-метрик, бо використовує позначену заглушку.

## 14 Джерела для цієї специфікації

1. Наданий звіт «ТБЧ_ЛР1_ПЗПІ-23-6_Ананьєв_Кілярова (1).pdf», 41 с., особливо с. 8–9, 15–26, 32–38.
2. «ЛР 1 — Аналіз і проєктування.pdf», раніше надіслана методичка, 5 с. Вона дозволила перевірити формальні вимоги першої роботи.
3. Надані методички «ЛР 2 — Блокчейн-частина», «ЛР 3 — Машинне навчання та інтеграція», «ЛР 4 — Експерименти та аналіз результатів».
4. Репозиторій ColdChain, коміт із вступу: contracts/interfaces.sol, ml/src/reproduce.py, tests/test_dataset.py, requirements.txt, .gitignore.

Вкладений файл «ПЗ 1 — Власний блокчейн з нуля» стосується іншого практичного заняття і не задає вимог до цієї лабораторної. Наукові публікації зі списку літератури ЛР 1 не проходили повторну повну бібліографічну перевірку в межах цієї специфікації.
