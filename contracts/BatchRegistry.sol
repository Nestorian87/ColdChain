// SPDX-License-Identifier: MIT
pragma solidity 0.8.28;

import {ColdChainAccess} from "./ColdChainAccess.sol";
import {Batch, Shipment, ShipmentAuthorization, ShipmentState, IShipmentEscrowV1 as IShipmentEscrow} from "../shared/interfaces/ColdChainV1.sol";

/// @notice Registers batches and enforces two-party custody and escrow authorization.
contract BatchRegistry is ColdChainAccess {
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

    /// @notice Role allowed to register new batches.
    bytes32 public constant SUPPLIER_ROLE = keccak256("SUPPLIER_ROLE");

    IShipmentEscrow private _escrow;
    uint256 private _lastBatchId;
    struct CustodyProposal { address recipient; uint256 shipmentId; }
    mapping(uint256 => Batch) private _batches;
    mapping(uint256 => ShipmentAuthorization) private _authorizations;
    mapping(uint256 => CustodyProposal) private _pending;

    /// @notice Assigns the first administrator and supplier.
    constructor(address admin, address supplier) {
        if (admin == address(0) || supplier == address(0)) revert ZeroAddress();
        _grantRole(DEFAULT_ADMIN_ROLE, admin);
        _grantRole(SUPPLIER_ROLE, supplier);
    }

    /// @notice Configure the escrow once, before authorizing a shipment.
    function configureEscrow(address escrowAddress) external onlyRole(DEFAULT_ADMIN_ROLE) {
        if (address(_escrow) != address(0)) revert AlreadyConfigured();
        if (escrowAddress == address(0)) revert ZeroAddress();
        if (!_references(escrowAddress, IShipmentEscrow.batchRegistry.selector, address(this))) revert InvalidConfiguration();
        _escrow = IShipmentEscrow(escrowAddress);
        emit EscrowConfigured(escrowAddress);
    }

    /// @notice Return the configured escrow address, or zero before configuration.
    function escrow() external view returns (address) { return address(_escrow); }

    /// @notice Register a batch owned and held by the supplier caller.
    function registerBatch(bytes32 metadataHash) external onlyRole(SUPPLIER_ROLE) whenNotPaused returns (uint256 batchId) {
        if (metadataHash == bytes32(0)) revert InvalidHash();
        batchId = ++_lastBatchId;
        _batches[batchId] = Batch(msg.sender, msg.sender, metadataHash);
        emit BatchRegistered(batchId, msg.sender, metadataHash);
    }

    /// @notice Authorize one buyer, carrier and exact ABI-encoded Terms hash.
    function authorizeShipment(uint256 batchId, address buyer, address carrier, bytes32 termsHash) external whenNotPaused {
        if (_batch(batchId).custodian != msg.sender) revert NotCustodian();
        if (_activeShipment(batchId) != 0) revert ActiveShipmentExists();
        CustodyProposal storage pending = _pending[batchId];
        if (pending.recipient != address(0) && pending.shipmentId == 0) revert PendingCustodyExists();
        if (buyer == address(0) || carrier == address(0)) revert ZeroAddress();
        if (buyer == carrier) revert AuthorizationMismatch();
        if (termsHash == bytes32(0)) revert InvalidHash();
        _authorizations[batchId] = ShipmentAuthorization(buyer, carrier, termsHash, true);
        emit ShipmentAuthorized(batchId, buyer, carrier, termsHash);
    }

    /// @notice Revoke the current unused shipment authorization.
    function revokeShipmentAuthorization(uint256 batchId) external whenNotPaused {
        if (_batch(batchId).custodian != msg.sender) revert NotCustodian();
        if (_activeShipment(batchId) != 0) revert ActiveShipmentExists();
        delete _authorizations[batchId];
        emit ShipmentAuthorizationRevoked(batchId);
    }

    /// @notice Escrow atomically consumes a matching authorization during creation.
    function consumeShipmentAuthorization(uint256 batchId, address buyer, address carrier, bytes32 termsHash) external whenNotPaused {
        if (msg.sender != address(_escrow)) revert OnlyEscrow();
        _batch(batchId);
        ShipmentAuthorization storage authorization = _authorizations[batchId];
        if (!authorization.exists || authorization.buyer != buyer || authorization.carrier != carrier
            || authorization.termsHash != termsHash) revert AuthorizationMismatch();
        delete _authorizations[batchId];
        delete _pending[batchId];
        emit ShipmentAuthorizationConsumed(batchId, buyer, carrier, termsHash);
    }

    /// @notice Propose an allowed custody handover to a nonzero recipient.
    function proposeCustody(uint256 batchId, address recipient) external whenNotPaused {
        address custodian = _batch(batchId).custodian;
        if (custodian != msg.sender) revert NotCustodian();
        if (recipient == address(0)) revert ZeroAddress();
        if (recipient == custodian) revert InvalidCustodyTransfer();
        uint256 active = _activeShipment(batchId);
        _checkTransfer(active, custodian, recipient);
        _pending[batchId] = CustodyProposal(recipient, active);
        emit CustodyProposed(batchId, recipient);
    }

    /// @notice Pending recipient accepts an allowed custody handover.
    function acceptCustody(uint256 batchId) external whenNotPaused {
        Batch storage batch = _batch(batchId);
        CustodyProposal storage pending = _pending[batchId];
        if (pending.recipient != msg.sender) revert NotRecipient();
        uint256 active = _activeShipment(batchId);
        if (pending.shipmentId != active) revert InvalidCustodyTransfer();
        _checkTransfer(active, batch.custodian, msg.sender);
        batch.custodian = msg.sender;
        delete _pending[batchId];
        delete _authorizations[batchId];
        emit CustodyAccepted(batchId, msg.sender);
    }

    /// @notice Return a known batch, otherwise revert UnknownBatch.
    function getBatch(uint256 batchId) external view returns (Batch memory) { return _batch(batchId); }

    /// @notice Return authorization, with exists=false when absent.
    function getShipmentAuthorization(uint256 batchId) external view returns (ShipmentAuthorization memory) {
        _batch(batchId);
        return _authorizations[batchId];
    }

    /// @notice Return the pending recipient of a known batch, or zero if none.
    function pendingCustody(uint256 batchId) external view returns (address) {
        _batch(batchId);
        CustodyProposal storage pending = _pending[batchId];
        return pending.shipmentId == _activeShipment(batchId) ? pending.recipient : address(0);
    }

    function _batch(uint256 id) private view returns (Batch storage batch) {
        batch = _batches[id];
        if (batch.supplier == address(0)) revert UnknownBatch(id);
    }

    function _activeShipment(uint256 id) private view returns (uint256) {
        return address(_escrow) == address(0) ? 0 : _escrow.activeShipmentForBatch(id);
    }

    function _checkTransfer(uint256 active, address from, address to) private view {
        if (active == 0) return;
        Shipment memory shipment = _escrow.getShipment(active);
        if (shipment.state == ShipmentState.Funded && to == shipment.carrier) return;
        if (shipment.state == ShipmentState.Delivered && from == shipment.carrier && to == shipment.buyer) return;
        revert InvalidCustodyTransfer();
    }
}
