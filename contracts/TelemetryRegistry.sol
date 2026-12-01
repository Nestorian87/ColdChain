// SPDX-License-Identifier: MIT
pragma solidity 0.8.28;

import {ColdChainAccess} from "./ColdChainAccess.sol";
import {Evidence, ModelRecord, Packet, Shipment, ShipmentState, IShipmentEscrowV1 as IShipmentEscrow} from "../shared/interfaces/ColdChainV1.sol";

/// @notice Stores sequential packet commitments, one forecast and a final proof per shipment.
contract TelemetryRegistry is ColdChainAccess {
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

    /// @notice Managed role held by the current oracle.
    bytes32 public constant ORACLE_ROLE = keccak256("ORACLE_ROLE");

    // The packet cursor shares the second metrics slot with the closing window and flags.
    struct TelemetryRecord {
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
        uint64 nextPacket;
        bytes32 root;
    }

    IShipmentEscrow private immutable _escrow;
    address private _oracle;
    mapping(bytes32 => ModelRecord) private _models;
    mapping(uint256 => TelemetryRecord) private _records;
    mapping(uint256 => mapping(uint64 => Packet)) private _packets;

    /// @notice Connects an escrow and appoints the administrator and initial oracle.
    constructor(address admin, address initialOracle, address escrowAddress) {
        if (admin == address(0) || initialOracle == address(0) || escrowAddress == address(0)) revert ZeroAddress();
        if (!_references(escrowAddress, IShipmentEscrow.telemetry.selector, address(0))) revert InvalidConfiguration();
        _escrow = IShipmentEscrow(escrowAddress);
        _oracle = initialOracle;
        _grantRole(DEFAULT_ADMIN_ROLE, admin);
        _grantRole(ORACLE_ROLE, initialOracle);
    }

    /// @notice Return the escrow address fixed at deployment.
    function escrow() external view returns (address) { return address(_escrow); }

    /// @notice Return the currently authorized oracle.
    function oracle() external view returns (address) { return _oracle; }

    /// @notice Administrator atomically replaces the exclusive oracle account.
    function replaceOracle(address newOracle) external onlyRole(DEFAULT_ADMIN_ROLE) {
        if (newOracle == address(0)) revert ZeroAddress();
        address oldOracle = _oracle;
        if (newOracle == oldOracle) revert ManagedOracleRole();
        _revokeRole(ORACLE_ROLE, oldOracle);
        _grantRole(ORACLE_ROLE, newOracle);
        _oracle = newOracle;
        emit OracleReplaced(oldOracle, newOracle);
    }

    /// @notice Grants an unmanaged role under its administrator's authority.
    function grantRole(bytes32 role, address account) public override {
        if (role == ORACLE_ROLE) revert ManagedOracleRole();
        super.grantRole(role, account);
    }

    /// @notice Revokes an unmanaged role under its administrator's authority.
    function revokeRole(bytes32 role, address account) public override {
        if (role == ORACLE_ROLE) revert ManagedOracleRole();
        super.revokeRole(role, account);
    }

    /// @notice Relinquishes an unmanaged role held by the caller.
    function renounceRole(bytes32 role, address callerConfirmation) public override {
        if (role == ORACLE_ROLE) revert ManagedOracleRole();
        super.renounceRole(role, callerConfirmation);
    }

    /// @notice Administrator immutably registers a new pipeline and manifest hash.
    function registerModel(bytes32 modelHash, bytes32 manifestHash) external onlyRole(DEFAULT_ADMIN_ROLE) {
        if (modelHash == bytes32(0) || manifestHash == bytes32(0)) revert InvalidHash();
        if (_models[modelHash].registered) revert ModelAlreadyRegistered();
        uint64 registeredAt = uint64(block.timestamp);
        _models[modelHash] = ModelRecord(manifestHash, registeredAt, true);
        emit ModelRegistered(modelHash, manifestHash, registeredAt);
    }

    /// @notice Return registration, with registered=false when absent.
    function getModel(bytes32 modelHash) external view returns (ModelRecord memory) { return _models[modelHash]; }

    /// @notice Oracle commits the next complete hourly window, even if samples are missing.
    function commitPacket(uint256 shipmentId, uint64 seq, bytes32 packetHash, uint64 from, uint64 to, uint16 validBps)
        external onlyRole(ORACLE_ROLE) whenNotPaused
    {
        Shipment memory shipment = _escrow.getShipment(shipmentId);
        if (shipment.state != ShipmentState.InTransit) revert InvalidState();
        TelemetryRecord storage record = _records[shipmentId];
        if (record.closed) revert AlreadyClosed();
        if (seq >= 24 || seq != record.nextPacket) revert InvalidSequence(record.nextPacket, seq);
        if (packetHash == bytes32(0)) revert InvalidHash();
        if (validBps > 10000) revert InvalidBps();
        if (from != shipment.startedAt + seq * 3600 || to != from + 3600) revert InvalidWindow();
        if (to > block.timestamp) revert TooEarly();
        bytes32 previous = seq == 0 ? _initialRoot(shipmentId) : record.root;
        bytes32 root = sha256(abi.encodePacked(previous, packetHash, seq, from, to, validBps));
        _packets[shipmentId][seq] = Packet(packetHash, from, to, validBps);
        record.nextPacket = seq + 1;
        record.root = root;
        emit PacketCommitted(shipmentId, seq, packetHash, from, to, validBps, root);
    }

    /// @notice Oracle stores one twelve-hour forecast and its immutable provenance.
    function submitForecast(uint256 shipmentId, uint16 scoreBps, bytes32 modelHash, bytes32 featuresHash, uint64 observedUntil)
        external onlyRole(ORACLE_ROLE) whenNotPaused
    {
        Shipment memory shipment = _escrow.getShipment(shipmentId);
        if (shipment.state != ShipmentState.InTransit) revert InvalidState();
        TelemetryRecord storage record = _records[shipmentId];
        if (record.closed) revert AlreadyClosed();
        if (record.hasForecast) revert AlreadyForecasted();
        if (scoreBps > 10000) revert InvalidScore();
        if (featuresHash == bytes32(0)) revert InvalidHash();
        if (!_models[modelHash].registered) revert ModelNotRegistered();
        if (modelHash != shipment.terms.modelHash) revert ModelMismatch();
        if (observedUntil != shipment.startedAt + 43200) revert InvalidWindow();
        if (block.timestamp < observedUntil) revert TooEarly();
        if (block.timestamp >= uint256(shipment.startedAt) + 86400) revert TooLate();
        if (record.nextPacket < 12) revert MissingPacket();
        record.hasForecast = true;
        record.scoreBps = scoreBps;
        record.modelHash = modelHash;
        record.featuresHash = featuresHash;
        record.observedUntil = observedUntil;
        emit ForecastSubmitted(shipmentId, modelHash, scoreBps, featuresHash, observedUntil);
    }

    /// @notice Oracle closes a complete set of 24 committed windows exactly once.
    function closeTelemetry(uint256 shipmentId, bytes32 proofHash, bytes32 packetRoot, uint32 breachSeconds, uint16 validBps,
        uint32 maxGapSeconds, uint64 from, uint64 to) external onlyRole(ORACLE_ROLE) whenNotPaused
    {
        Shipment memory shipment = _escrow.getShipment(shipmentId);
        if (shipment.state != ShipmentState.InTransit && shipment.state != ShipmentState.Delivered) revert InvalidState();
        TelemetryRecord storage record = _records[shipmentId];
        if (record.closed) revert AlreadyClosed();
        if (record.nextPacket != 24) revert MissingPacket();
        if (proofHash == bytes32(0)) revert InvalidHash();
        if (packetRoot != record.root) revert PacketRootMismatch();
        if (from != shipment.startedAt || to != shipment.startedAt + 86400
            || breachSeconds > 86400 || maxGapSeconds > 86400) revert InvalidWindow();
        // An accepted packet 23 already proves to <= timestamp on this chain.
        if (validBps > 10000) revert InvalidBps();
        record.proofHash = proofHash;
        record.breachSeconds = breachSeconds;
        record.validBps = validBps;
        record.maxGapSeconds = maxGapSeconds;
        record.from = from;
        record.to = to;
        record.closed = true;
        emit TelemetryClosed(shipmentId, proofHash, packetRoot, breachSeconds, validBps, maxGapSeconds, from, to);
    }

    /// @notice Return evidence for a known shipment; use hasForecast and closed flags.
    function getEvidence(uint256 shipmentId) external view returns (Evidence memory) {
        Shipment memory shipment = _escrow.getShipment(shipmentId);
        TelemetryRecord storage record = _records[shipmentId];
        return Evidence(record.proofHash, record.modelHash, record.featuresHash, record.scoreBps,
            record.validBps, record.breachSeconds, record.maxGapSeconds, record.observedUntil,
            record.from, record.to, record.closed, record.hasForecast, _root(shipmentId, shipment.startedAt));
    }

    /// @notice Return a committed packet; otherwise revert UnknownPacket.
    function getPacket(uint256 shipmentId, uint64 seq) external view returns (Packet memory) {
        _escrow.getShipment(shipmentId);
        Packet memory packet = _packets[shipmentId][seq];
        if (packet.packetHash == bytes32(0)) revert UnknownPacket(shipmentId, seq);
        return packet;
    }

    /// @notice Return the next packet index, 0 to 24, for a known shipment.
    function nextPacketSeq(uint256 shipmentId) external view returns (uint64) {
        _escrow.getShipment(shipmentId);
        return _records[shipmentId].nextPacket;
    }

    /// @notice Return rolling root, root0 after start with no packets, or zero before start.
    function packetsRoot(uint256 shipmentId) external view returns (bytes32) {
        return _root(shipmentId, _escrow.getShipment(shipmentId).startedAt);
    }

    function _root(uint256 id, uint64 startedAt) private view returns (bytes32) {
        if (startedAt == 0) return bytes32(0);
        TelemetryRecord storage record = _records[id];
        return record.nextPacket == 0 ? _initialRoot(id) : record.root;
    }

    function _initialRoot(uint256 id) private view returns (bytes32) {
        return sha256(abi.encodePacked("ColdChainPackets:v1", block.chainid, address(this), id));
    }
}
