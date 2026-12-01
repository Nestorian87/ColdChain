// SPDX-License-Identifier: MIT
pragma solidity 0.8.28;

import {Math} from "@openzeppelin/contracts/utils/math/Math.sol";
import {ReentrancyGuard} from "@openzeppelin/contracts/utils/ReentrancyGuard.sol";
import {ColdChainAccess} from "./ColdChainAccess.sol";
import {Terms, Shipment, ShipmentState, DisputeSource, Evidence, IBatchRegistryV1 as IBatchRegistry, ITelemetryRegistryV1 as ITelemetryRegistry} from "../shared/interfaces/ColdChainV1.sol";

/// @notice Holds deposits and allocates credits according to custody, evidence and deadlines.
contract ShipmentEscrow is ColdChainAccess, ReentrancyGuard {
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

    /// @notice Role allowed to resolve an active dispute.
    bytes32 public constant ARBITER_ROLE = keccak256("ARBITER_ROLE");

    uint64 private constant TRIP = 86400;
    uint64 private constant CHALLENGE = 86400;
    uint64 private constant GRACE = 172800;
    uint64 private constant ARBITRATION = 604800;
    uint16 private constant BASIS = 10000;

    IBatchRegistry private immutable _batchRegistry;
    ITelemetryRegistry private _telemetry;
    uint256 private _lastShipmentId;
    mapping(uint256 => Shipment) private _shipments;
    mapping(uint256 => uint256) private _proposalBuyerCredit;

    /// @notice Return the account's total unwithdrawn credit in wei.
    mapping(address account => uint256) public credits;
    /// @notice Return the active shipment ID for a batch, or zero.
    mapping(uint256 batchId => uint256) public activeShipmentForBatch;
    /// @notice Return the total amount still locked in unfinished shipments.
    uint256 public totalLocked;
    /// @notice Return all unwithdrawn account credits combined.
    uint256 public totalCredits;

    /// @notice Connects the batch registry and assigns administrator and arbiter roles.
    constructor(address admin, address arbiter, address batches) {
        if (admin == address(0) || arbiter == address(0) || batches == address(0)) revert ZeroAddress();
        if (batches.code.length == 0) revert InvalidConfiguration();
        _batchRegistry = IBatchRegistry(batches);
        _grantRole(DEFAULT_ADMIN_ROLE, admin);
        _grantRole(ARBITER_ROLE, arbiter);
    }

    /// @notice Return the batch registry address fixed at deployment.
    function batchRegistry() external view returns (address) { return address(_batchRegistry); }

    /// @notice Return telemetry address, or zero before configuration.
    function telemetry() external view returns (address) { return address(_telemetry); }

    /// @notice Configure matching telemetry once, before creating any shipments.
    function configureTelemetry(address telemetryAddress) external onlyRole(DEFAULT_ADMIN_ROLE) {
        if (address(_telemetry) != address(0)) revert AlreadyConfigured();
        if (telemetryAddress == address(0)) revert ZeroAddress();
        if (!_references(telemetryAddress, ITelemetryRegistry.escrow.selector, address(this))) revert InvalidConfiguration();
        _telemetry = ITelemetryRegistry(telemetryAddress);
        emit TelemetryConfigured(telemetryAddress);
    }

    /// @notice Create and fund an authorized shipment with exactly Terms.agreedFee wei.
    function createShipment(uint256 batchId, address carrier, Terms calldata terms)
        external payable whenNotPaused returns (uint256 shipmentId)
    {
        if (address(_telemetry) == address(0)) revert InvalidConfiguration();
        if (carrier == address(0)) revert ZeroAddress();
        if (carrier == msg.sender) revert UnauthorizedParty();
        if (msg.value == 0 || msg.value != terms.agreedFee) revert IncorrectDeposit();
        if (activeShipmentForBatch[batchId] != 0) revert ActiveShipmentExists();
        _checkTerms(terms);
        shipmentId = ++_lastShipmentId;
        Shipment storage shipment = _shipments[shipmentId];
        shipment.batchId = batchId;
        shipment.buyer = msg.sender;
        shipment.carrier = carrier;
        shipment.fee = msg.value;
        // The authorized and deposited fee are equal. Store it once and reconstruct Terms on read.
        shipment.terms = Terms(0, terms.minTempDeciC, terms.maxTempDeciC, terms.breachLimitSeconds, terms.penaltyBps,
            terms.riskThresholdBps, terms.minValidBps, terms.sampleStepSeconds, terms.maxGapSeconds, terms.startBy,
            terms.deadline, terms.modelHash);
        activeShipmentForBatch[batchId] = shipmentId;
        totalLocked += msg.value;
        // A failed authorization rolls back the reservation and deposit with the whole transaction.
        _batchRegistry.consumeShipmentAuthorization(batchId, msg.sender, carrier, keccak256(abi.encode(terms)));
        emit ShipmentCreated(shipmentId, batchId, msg.sender, carrier, msg.value);
    }

    /// @notice Carrier starts a funded shipment while holding custody, on or before startBy.
    function startShipment(uint256 shipmentId) external whenNotPaused {
        Shipment storage shipment = _inState(shipmentId, ShipmentState.Funded);
        if (msg.sender != shipment.carrier) revert UnauthorizedParty();
        if (block.timestamp > shipment.terms.startBy) revert TooLate();
        if (_batchRegistry.getBatch(shipment.batchId).custodian != msg.sender) revert CustodyMismatch();
        shipment.state = ShipmentState.InTransit;
        shipment.startedAt = uint64(block.timestamp);
        emit ShipmentStarted(shipmentId, shipment.startedAt);
    }

    /// @notice Carrier declares delivery after 24 hours, within the completion grace limit.
    function markDelivered(uint256 shipmentId) external whenNotPaused {
        Shipment storage shipment = _inState(shipmentId, ShipmentState.InTransit);
        if (msg.sender != shipment.carrier) revert UnauthorizedParty();
        if (block.timestamp < uint256(shipment.startedAt) + TRIP) revert TooEarly();
        _withinGrace(shipment);
        shipment.state = ShipmentState.Delivered;
        shipment.deliveredAt = uint64(block.timestamp);
        emit Delivered(shipmentId, shipment.deliveredAt);
    }

    /// @notice Anyone proposes deterministic settlement or opens an automatic dispute.
    function proposeSettlement(uint256 shipmentId) external whenNotPaused {
        Shipment storage shipment = _inState(shipmentId, ShipmentState.Delivered);
        _withinGrace(shipment);
        if (_batchRegistry.getBatch(shipment.batchId).custodian != shipment.buyer) revert CustodyMismatch();
        Evidence memory evidence = _telemetry.getEvidence(shipmentId);
        if (!evidence.closed) revert EvidenceNotClosed();

        (bytes32 reason, uint256 buyerCredit) = _decision(shipment, evidence);
        if (reason != bytes32(0)) {
            _dispute(shipmentId, shipment, reason, DisputeSource.Automatic);
            return;
        }

        shipment.state = ShipmentState.Proposed;
        shipment.challengeUntil = uint64(block.timestamp) + CHALLENGE;
        _proposalBuyerCredit[shipmentId] = buyerCredit;
        emit SettlementProposed(shipmentId, buyerCredit, shipment.fee - buyerCredit, shipment.challengeUntil);
    }

    /// @notice Buyer or carrier challenges before challengeUntil, including while paused.
    function challenge(uint256 shipmentId, bytes32 reasonHash) external {
        Shipment storage shipment = _inState(shipmentId, ShipmentState.Proposed);
        if (msg.sender != shipment.buyer && msg.sender != shipment.carrier) revert UnauthorizedParty();
        if (reasonHash == bytes32(0)) revert InvalidHash();
        if (block.timestamp >= shipment.challengeUntil) revert TooLate();
        delete _proposalBuyerCredit[shipmentId];
        _dispute(shipmentId, shipment, reasonHash, DisputeSource.PartyChallenge);
    }

    /// @notice Anyone finalizes an unchallenged proposal at or after challengeUntil.
    function finalize(uint256 shipmentId) external whenNotPaused {
        _finalizeProposal(shipmentId, _inState(shipmentId, ShipmentState.Proposed));
    }

    function _finalizeProposal(uint256 shipmentId, Shipment storage shipment) private {
        if (block.timestamp < shipment.challengeUntil) revert TooEarly();
        uint256 buyerCredit = _proposalBuyerCredit[shipmentId];
        delete _proposalBuyerCredit[shipmentId];
        _settle(shipmentId, shipment, shipment.fee - buyerCredit);
    }

    /// @notice Arbiter allocates the deposit before the arbitration deadline.
    function resolveDispute(uint256 shipmentId, uint16 carrierBps) external onlyRole(ARBITER_ROLE) whenNotPaused {
        Shipment storage shipment = _inState(shipmentId, ShipmentState.Disputed);
        if (carrierBps > BASIS) revert InvalidBps();
        if (block.timestamp >= uint256(shipment.disputedAt) + ARBITRATION) revert TooLate();
        _settle(shipmentId, shipment, Math.mulDiv(shipment.fee, carrierBps, BASIS));
    }

    /// @notice Anyone invokes the state-specific timeout, including while paused.
    function timeout(uint256 shipmentId) external {
        Shipment storage shipment = _shipment(shipmentId);
        ShipmentState state = shipment.state;
        if (state == ShipmentState.Funded) {
            if (block.timestamp <= shipment.terms.startBy) revert TooEarly();
            _allocate(shipment, ShipmentState.Cancelled, 0);
            emit Cancelled(shipmentId, shipment.buyerCredit);
        } else if (state == ShipmentState.InTransit || state == ShipmentState.Delivered) {
            if (block.timestamp <= uint256(shipment.terms.deadline) + GRACE) revert TooEarly();
            _dispute(shipmentId, shipment, keccak256("SHIPMENT_TIMEOUT"), DisputeSource.Timeout);
        } else if (state == ShipmentState.Disputed) {
            if (block.timestamp < uint256(shipment.disputedAt) + ARBITRATION) revert TooEarly();
            _settle(shipmentId, shipment, shipment.fee / 2);
        } else if (state == ShipmentState.Proposed && paused()) {
            // Preserve the challenge window and leave an additional arbitration interval for recovery.
            if (block.timestamp < uint256(shipment.challengeUntil) + ARBITRATION) revert TooEarly();
            _finalizeProposal(shipmentId, shipment);
        } else {
            revert InvalidState();
        }
    }

    /// @notice Withdraw the caller's accumulated credit, including while paused.
    function withdraw() external nonReentrant {
        _withdraw(payable(msg.sender));
    }

    /// @notice Send the caller's credit to a payable destination, including while paused.
    function withdrawTo(address payable recipient) external nonReentrant {
        if (recipient == address(0)) revert ZeroAddress();
        _withdraw(recipient);
    }

    function _withdraw(address payable recipient) private {
        uint256 amount = credits[msg.sender];
        if (amount == 0) revert NothingToWithdraw();
        delete credits[msg.sender];
        totalCredits -= amount;
        (bool success,) = recipient.call{value: amount}("");
        if (!success) revert TransferFailed();
        emit Withdrawn(msg.sender, amount);
    }

    /// @notice Return a known shipment, otherwise revert UnknownShipment.
    function getShipment(uint256 shipmentId) external view returns (Shipment memory) {
        Shipment memory shipment = _shipment(shipmentId);
        shipment.terms.agreedFee = shipment.fee;
        return shipment;
    }

    function _shipment(uint256 id) private view returns (Shipment storage shipment) {
        shipment = _shipments[id];
        if (shipment.buyer == address(0)) revert UnknownShipment(id);
    }

    function _inState(uint256 id, ShipmentState state) private view returns (Shipment storage shipment) {
        shipment = _shipment(id);
        if (shipment.state != state) revert InvalidState();
    }

    function _checkTerms(Terms calldata terms) private view {
        if (terms.minTempDeciC >= terms.maxTempDeciC || terms.penaltyBps > BASIS
            || terms.riskThresholdBps > BASIS || terms.minValidBps == 0 || terms.minValidBps > BASIS
            || terms.breachLimitSeconds > TRIP || terms.sampleStepSeconds != 600 || terms.maxGapSeconds < 600
            || terms.maxGapSeconds > TRIP || terms.maxGapSeconds % 600 != 0 || terms.startBy < block.timestamp
            || terms.deadline < uint256(terms.startBy) + TRIP || terms.deadline > type(uint64).max - GRACE
            || terms.modelHash == bytes32(0) || !_telemetry.getModel(terms.modelHash).registered) revert InvalidTerms();
    }

    function _withinGrace(Shipment storage shipment) private view {
        if (block.timestamp > uint256(shipment.terms.deadline) + GRACE) revert TooLate();
    }

    function _decision(Shipment storage shipment, Evidence memory evidence) private view returns (bytes32, uint256) {
        Terms storage terms = shipment.terms;
        if (shipment.deliveredAt > terms.deadline) return (keccak256("LATE_DELIVERY"), 0);
        if (evidence.validBps < terms.minValidBps) return (keccak256("LOW_COVERAGE"), 0);
        if (evidence.maxGapSeconds > terms.maxGapSeconds) return (keccak256("LARGE_GAP"), 0);
        if (!evidence.hasForecast) return (keccak256("MISSING_FORECAST"), 0);
        if (evidence.breachSeconds <= terms.breachLimitSeconds) return (bytes32(0), 0);
        if (evidence.scoreBps < terms.riskThresholdBps) return (keccak256("FORECAST_CONFLICT"), 0);
        return (bytes32(0), Math.mulDiv(shipment.fee, terms.penaltyBps, BASIS));
    }

    function _dispute(uint256 id, Shipment storage shipment, bytes32 reason, DisputeSource source) private {
        shipment.state = ShipmentState.Disputed;
        shipment.disputedAt = uint64(block.timestamp);
        emit Disputed(id, reason, source, shipment.disputedAt);
    }

    function _settle(uint256 id, Shipment storage shipment, uint256 carrierCredit) private {
        _allocate(shipment, ShipmentState.Settled, carrierCredit);
        emit Settled(id, shipment.buyerCredit, carrierCredit);
    }

    function _allocate(Shipment storage shipment, ShipmentState state, uint256 carrierCredit) private {
        uint256 fee = shipment.fee;
        uint256 buyerCredit = fee - carrierCredit;
        shipment.state = state;
        shipment.buyerCredit = buyerCredit;
        shipment.carrierCredit = carrierCredit;
        delete activeShipmentForBatch[shipment.batchId];
        totalLocked -= fee;
        totalCredits += fee;
        if (buyerCredit != 0) credits[shipment.buyer] += buyerCredit;
        if (carrierCredit != 0) credits[shipment.carrier] += carrierCredit;
    }
}
