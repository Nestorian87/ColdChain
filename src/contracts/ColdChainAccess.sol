// SPDX-License-Identifier: MIT
pragma solidity 0.8.28;

import {AccessControl} from "@openzeppelin/contracts/access/AccessControl.sol";
import {Pausable} from "@openzeppelin/contracts/utils/Pausable.sol";

/// @dev Shared role-based pause controls.
abstract contract ColdChainAccess is AccessControl, Pausable {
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

    /// @notice Return the interface specification version, exactly "1.0".
    function specVersion() external pure returns (string memory) { return "1.0"; }

    /// @notice Administrator pauses the operations listed in the specification.
    function pause() external onlyRole(DEFAULT_ADMIN_ROLE) { _pause(); }

    /// @notice Administrator resumes paused operations.
    function unpause() external onlyRole(DEFAULT_ADMIN_ROLE) { _unpause(); }

    function _references(address target, bytes4 selector, address expected) internal view returns (bool) {
        (bool success, bytes memory result) = target.staticcall(abi.encodeWithSelector(selector));
        return success && result.length == 32 && uint256(bytes32(result)) == uint160(expected);
    }
}
