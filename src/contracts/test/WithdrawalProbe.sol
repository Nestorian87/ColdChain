// SPDX-License-Identifier: MIT
pragma solidity 0.8.28;

import {ShipmentEscrow} from "../ShipmentEscrow.sol";
import {Terms, IShipmentEscrowV1 as IShipmentEscrow} from "../../shared/interfaces/ColdChainV1.sol";

/// @dev Test-only probe of the same OpenZeppelin guard used by withdraw.
contract WithdrawalGuardProbe is ShipmentEscrow {
    constructor(address admin, address arbiter, address batches) ShipmentEscrow(admin, arbiter, batches) {}

    function checkNestedEntry() external nonReentrant {
        this.withdraw();
    }
}

/// @dev A recipient that rejects ETH until toggled.
contract UnavailableRecipient {
    error RecipientUnavailable();
    bool private _unavailable = true;

    function create(IShipmentEscrow escrow, uint256 batchId, address carrier, Terms calldata terms) external payable {
        escrow.createShipment{value: msg.value}(batchId, carrier, terms);
    }

    function withdraw(IShipmentEscrow escrow) external { escrow.withdraw(); }

    function withdrawTo(ShipmentEscrow escrow, address payable recipient) external { escrow.withdrawTo(recipient); }

    function setAvailable() external { _unavailable = false; }

    receive() external payable {
        if (_unavailable) revert RecipientUnavailable();
    }
}
