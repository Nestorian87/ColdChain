// SPDX-License-Identifier: MIT
pragma solidity ^0.8.28;

/// @notice ColdChain functionality contract v1.0, 2026-12-01.
/// @dev Design interfaces only. No business implementation or deployment is included.
enum ShipmentState { Funded, InTransit, Delivered, Proposed, Disputed, Settled, Cancelled }
enum DisputeSource { Automatic, PartyChallenge, Timeout }

struct Terms {
    uint256 agreedFee;
    int16 minTempDeciC;
    int16 maxTempDeciC;
    uint32 breachLimitSeconds;
    uint16 penaltyBps;
    uint16 riskThresholdBps;
    uint16 minValidBps;
    uint32 sampleStepSeconds;
    uint32 maxGapSeconds;
    uint64 startBy;
    uint64 deadline;
    bytes32 modelHash;
}
struct Batch { address supplier; address custodian; bytes32 metadataHash; }
struct ShipmentAuthorization { address buyer; address carrier; bytes32 termsHash; bool exists; }
struct Packet { bytes32 packetHash; uint64 from; uint64 to; uint16 validBps; }
struct ModelRecord { bytes32 manifestHash; uint64 registeredAt; bool registered; }
struct Evidence {
    bytes32 proofHash;
    bytes32 modelHash;
    bytes32 featuresHash;
    uint16 scoreBps;
    uint16 validBps;
    uint32 breachSeconds;
    uint32 maxGapSeconds;
    uint64 observedUntil;
    uint64 from;
    uint64 to;
    bool closed;
    bool hasForecast;
    bytes32 packetsRoot;
}
struct Shipment {
    uint256 batchId;
    address buyer;
    address carrier;
    uint256 fee;
    ShipmentState state;
    Terms terms;
    uint64 startedAt;
    uint64 deliveredAt;
    uint64 challengeUntil;
    uint64 disputedAt;
    uint256 buyerCredit;
    uint256 carrierCredit;
}

/// @notice Shared control surface; role semantics follow OpenZeppelin AccessControl.
interface IColdChainControlV1 {
    error AccessControlUnauthorizedAccount(address account, bytes32 neededRole);
    error AccessControlBadConfirmation();
    error EnforcedPause();
    error ExpectedPause();
    error ZeroAddress();
    error InvalidHash();
    error InvalidBps();
    error AlreadyConfigured();
    error InvalidConfiguration();
    error ActiveShipmentExists();
    error UnknownShipment(uint256 shipmentId);
    error InvalidState();
    error TooEarly();
    error TooLate();

    event RoleGranted(bytes32 indexed role, address indexed account, address indexed sender);
    event RoleRevoked(bytes32 indexed role, address indexed account, address indexed sender);
    event RoleAdminChanged(bytes32 indexed role, bytes32 indexed previousAdminRole, bytes32 indexed newAdminRole);
    event Paused(address account);
    event Unpaused(address account);

    /// @notice Return the interface specification version, exactly "1.0".
    function specVersion() external pure returns (string memory);
    /// @notice Return the default administrator role identifier.
    function DEFAULT_ADMIN_ROLE() external view returns (bytes32);
    /// @notice Return whether an account holds a role in this contract.
    function hasRole(bytes32 role, address account) external view returns (bool);
    /// @notice Return the administrator role of a role.
    function getRoleAdmin(bytes32 role) external view returns (bytes32);
    /// @notice Grant a role; ORACLE_ROLE is managed exclusively by replaceOracle.
    function grantRole(bytes32 role, address account) external;
    /// @notice Revoke a role; ORACLE_ROLE is managed exclusively by replaceOracle.
    function revokeRole(bytes32 role, address account) external;
    /// @notice Renounce a role; ORACLE_ROLE is managed exclusively by replaceOracle.
    function renounceRole(bytes32 role, address callerConfirmation) external;
    /// @notice Return this contract's emergency pause flag.
    function paused() external view returns (bool);
    /// @notice Administrator pauses the operations listed in the specification.
    function pause() external;
    /// @notice Administrator resumes paused operations.
    function unpause() external;
}

interface IBatchRegistryV1 is IColdChainControlV1 {
    error UnknownBatch(uint256 batchId);
    error NotCustodian();
    error NotRecipient();
    error AuthorizationMismatch();
    error InvalidCustodyTransfer();
    error PendingCustodyExists();
    error OnlyEscrow();

    event EscrowConfigured(address indexed escrow);
    event BatchRegistered(uint256 indexed batchId, address indexed supplier, bytes32 metadataHash);
    event ShipmentAuthorized(uint256 indexed batchId, address indexed buyer, address indexed carrier, bytes32 termsHash);
    event ShipmentAuthorizationRevoked(uint256 indexed batchId);
    event ShipmentAuthorizationConsumed(uint256 indexed batchId, address indexed buyer, address indexed carrier, bytes32 termsHash);
    event CustodyProposed(uint256 indexed batchId, address indexed recipient);
    event CustodyAccepted(uint256 indexed batchId, address indexed custodian);

    /// @notice Return the supplier role identifier.
    function SUPPLIER_ROLE() external view returns (bytes32);
    /// @notice Configure the escrow once, before authorizing a shipment.
    function configureEscrow(address escrowAddress) external;
    /// @notice Return the configured escrow address, or zero before configuration.
    function escrow() external view returns (address);
    /// @notice Register a batch owned and held by the supplier caller.
    function registerBatch(bytes32 metadataHash) external returns (uint256 batchId);
    /// @notice Authorize one buyer, carrier and exact ABI-encoded Terms hash.
    function authorizeShipment(uint256 batchId, address buyer, address carrier, bytes32 termsHash) external;
    /// @notice Revoke the current unused shipment authorization.
    function revokeShipmentAuthorization(uint256 batchId) external;
    /// @notice Escrow atomically consumes a matching authorization during creation.
    function consumeShipmentAuthorization(uint256 batchId, address buyer, address carrier, bytes32 termsHash) external;
    /// @notice Propose an allowed custody handover to a nonzero recipient.
    function proposeCustody(uint256 batchId, address recipient) external;
    /// @notice Pending recipient accepts an allowed custody handover.
    function acceptCustody(uint256 batchId) external;
    /// @notice Return a known batch, otherwise revert UnknownBatch.
    function getBatch(uint256 batchId) external view returns (Batch memory);
    /// @notice Return authorization, with exists=false when absent.
    function getShipmentAuthorization(uint256 batchId) external view returns (ShipmentAuthorization memory);
    /// @notice Return the pending recipient of a known batch, or zero if none.
    function pendingCustody(uint256 batchId) external view returns (address);
}

interface ITelemetryRegistryV1 is IColdChainControlV1 {
    error UnknownPacket(uint256 shipmentId, uint64 seq);
    error InvalidSequence(uint64 expected, uint64 actual);
    error InvalidWindow();
    error InvalidScore();
    error ModelNotRegistered();
    error ModelAlreadyRegistered();
    error ModelMismatch();
    error AlreadyForecasted();
    error AlreadyClosed();
    error MissingPacket();
    error PacketRootMismatch();
    error ManagedOracleRole();

    event OracleReplaced(address indexed previousOracle, address indexed newOracle);
    event ModelRegistered(bytes32 indexed modelHash, bytes32 manifestHash, uint64 registeredAt);
    event PacketCommitted(uint256 indexed shipmentId, uint64 indexed seq, bytes32 packetHash, uint64 from, uint64 to, uint16 validBps, bytes32 packetsRoot);
    event ForecastSubmitted(uint256 indexed shipmentId, bytes32 indexed modelHash, uint16 scoreBps, bytes32 featuresHash, uint64 observedUntil);
    event TelemetryClosed(uint256 indexed shipmentId, bytes32 proofHash, bytes32 packetsRoot, uint32 breachSeconds, uint16 validBps, uint32 maxGapSeconds, uint64 from, uint64 to);

    /// @notice Return the oracle role identifier.
    function ORACLE_ROLE() external view returns (bytes32);
    /// @notice Return the escrow address fixed at deployment.
    function escrow() external view returns (address);
    /// @notice Return the currently authorized oracle.
    function oracle() external view returns (address);
    /// @notice Administrator atomically replaces the exclusive oracle account.
    function replaceOracle(address newOracle) external;
    /// @notice Administrator immutably registers a new pipeline and manifest hash.
    function registerModel(bytes32 modelHash, bytes32 manifestHash) external;
    /// @notice Return registration, with registered=false when absent.
    function getModel(bytes32 modelHash) external view returns (ModelRecord memory);
    /// @notice Oracle commits the next complete hourly window, even if samples are missing.
    function commitPacket(uint256 shipmentId, uint64 seq, bytes32 packetHash, uint64 from, uint64 to, uint16 validBps) external;
    /// @notice Oracle stores one twelve-hour forecast and its immutable provenance.
    function submitForecast(uint256 shipmentId, uint16 scoreBps, bytes32 modelHash, bytes32 featuresHash, uint64 observedUntil) external;
    /// @notice Oracle closes a complete set of 24 committed windows exactly once.
    function closeTelemetry(uint256 shipmentId, bytes32 proofHash, bytes32 packetRoot, uint32 breachSeconds, uint16 validBps, uint32 maxGapSeconds, uint64 from, uint64 to) external;
    /// @notice Return evidence for a known shipment; use hasForecast and closed flags.
    function getEvidence(uint256 shipmentId) external view returns (Evidence memory);
    /// @notice Return a committed packet; otherwise revert UnknownPacket.
    function getPacket(uint256 shipmentId, uint64 seq) external view returns (Packet memory);
    /// @notice Return the next packet index, 0 to 24, for a known shipment.
    function nextPacketSeq(uint256 shipmentId) external view returns (uint64);
    /// @notice Return rolling root, root0 after start with no packets, or zero before start.
    function packetsRoot(uint256 shipmentId) external view returns (bytes32);
}

interface IShipmentEscrowV1 is IColdChainControlV1 {
    error UnauthorizedParty();
    error InvalidTerms();
    error IncorrectDeposit();
    error EvidenceNotClosed();
    error CustodyMismatch();
    error TransferFailed();
    error NothingToWithdraw();

    event TelemetryConfigured(address indexed telemetry);
    event ShipmentCreated(uint256 indexed shipmentId, uint256 indexed batchId, address indexed buyer, address carrier, uint256 fee);
    event ShipmentStarted(uint256 indexed shipmentId, uint64 startedAt);
    event Delivered(uint256 indexed shipmentId, uint64 deliveredAt);
    event SettlementProposed(uint256 indexed shipmentId, uint256 buyerCredit, uint256 carrierCredit, uint64 challengeUntil);
    event Disputed(uint256 indexed shipmentId, bytes32 reasonHash, DisputeSource source, uint64 disputedAt);
    event Settled(uint256 indexed shipmentId, uint256 buyerCredit, uint256 carrierCredit);
    event Cancelled(uint256 indexed shipmentId, uint256 buyerRefund);
    event Withdrawn(address indexed account, uint256 amount);

    /// @notice Return the arbiter role identifier.
    function ARBITER_ROLE() external view returns (bytes32);
    /// @notice Return the batch registry address fixed at deployment.
    function batchRegistry() external view returns (address);
    /// @notice Configure matching telemetry once, before creating any shipments.
    function configureTelemetry(address telemetryAddress) external;
    /// @notice Return telemetry address, or zero before configuration.
    function telemetry() external view returns (address);
    /// @notice Create and fund an authorized shipment with exactly Terms.agreedFee wei.
    function createShipment(uint256 batchId, address carrier, Terms calldata terms) external payable returns (uint256 shipmentId);
    /// @notice Carrier starts a funded shipment while holding custody, on or before startBy.
    function startShipment(uint256 shipmentId) external;
    /// @notice Carrier declares delivery after 24 hours, within the completion grace limit.
    function markDelivered(uint256 shipmentId) external;
    /// @notice Anyone proposes deterministic settlement or opens an automatic dispute.
    function proposeSettlement(uint256 shipmentId) external;
    /// @notice Buyer or carrier challenges before challengeUntil, including while paused.
    function challenge(uint256 shipmentId, bytes32 reasonHash) external;
    /// @notice Anyone finalizes an unchallenged proposal at or after challengeUntil.
    function finalize(uint256 shipmentId) external;
    /// @notice Arbiter allocates the deposit before the arbitration deadline.
    function resolveDispute(uint256 shipmentId, uint16 carrierBps) external;
    /// @notice Anyone invokes the state-specific timeout, including while paused.
    function timeout(uint256 shipmentId) external;
    /// @notice Withdraw the caller's accumulated credit, including while paused.
    function withdraw() external;
    /// @notice Return a known shipment, otherwise revert UnknownShipment.
    function getShipment(uint256 shipmentId) external view returns (Shipment memory);
    /// @notice Return the account's total unwithdrawn credit in wei.
    function credits(address account) external view returns (uint256);
    /// @notice Return the active shipment ID for a batch, or zero.
    function activeShipmentForBatch(uint256 batchId) external view returns (uint256);
    /// @notice Return the total amount still locked in unfinished shipments.
    function totalLocked() external view returns (uint256);
    /// @notice Return all unwithdrawn account credits combined.
    function totalCredits() external view returns (uint256);
}
