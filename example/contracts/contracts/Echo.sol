// SPDX-License-Identifier: MIT
pragma solidity ^0.8.28;

contract Echo {
    event LogEcho(string message, address indexed sender, uint256 timestamp);

    function echo(string calldata message) external {
        emit LogEcho(message, msg.sender, block.timestamp);
    }
}
