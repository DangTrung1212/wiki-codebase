---
title: Checkout Flow
code_refs:
  - CheckoutService
  - applyDiscount
tags:
  - payments
  - orders
---

# Checkout Flow

Our checkout system handles order processing and payment.

## Discount Logic

The [[applyDiscount]] function calculates discounts based on user tier.

### Stacking Rules

Multiple discounts can stack up to 50% total. See [[CheckoutService.validateDiscounts]] for implementation.

## Payment Processing

We use [[processPayment]] to handle credit card transactions.
