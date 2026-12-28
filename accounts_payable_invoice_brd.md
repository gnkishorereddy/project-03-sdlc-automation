# Business Requirement Document (BRD)

## Project: Accounts Payable Invoice Validation & Three-Way Matching

### Business Objective

Develop an invoice validation engine for an enterprise Accounts Payable (AP) team. The engine shall reconcile supplier invoices against approved purchase orders (POs) and goods receipt records (GRNs), identify payment exceptions, and determine the appropriate approval route. The objective is to reduce manual reconciliation effort and prevent duplicate or excess invoice processing.

### Scope

This release is a batch-processing prototype for domestic INR purchase invoices. It consumes structured source data and produces reconciliation decisions. Actual payment execution, tax validation and ERP integration are out of scope.

### Functional Requirements

**BR-001: Batch Input**

The system shall accept a JSON file containing purchase orders, goods receipts and supplier invoices. Purchase orders contain PO ID, supplier ID, currency, approval status and lines with line ID, ordered quantity and unit price. Goods receipts contain PO ID, line ID and accepted quantity. Invoices contain invoice number, supplier ID, PO ID, currency and lines with PO line ID, billed quantity and unit price.

**BR-002: Input Validation**

The system shall validate required fields, unique PO and PO line identifiers within their respective scopes, positive integer quantities, non-negative unit prices and INR currency. Duplicate line IDs within an invoice are invalid. Malformed invoices shall be flagged without preventing the processing of other invoices. Invalid purchase order or receipt data shall stop the batch with a descriptive error.

**BR-003: Duplicate Invoice Detection**

The system shall detect repeated supplier ID and invoice number combinations within the batch, ignoring leading/trailing spaces and case. The first invoice with valid identifying fields shall be processed; later duplicates shall be marked as exceptions regardless of the first invoice's outcome.

**BR-004: Purchase Order Verification**

The system shall ensure that the referenced PO exists, is approved, and has the same supplier and currency as the invoice. Each invoice line must reference an existing PO line.

**BR-005: Three-Way Quantity Matching**

For each invoice line, the billed quantity must not exceed the lower of the ordered quantity and the total accepted goods receipt quantity, less quantities already allocated to matched invoices in the same batch. Exceptions must not consume received quantities. Process invoices in input order.

**BR-006: Price Tolerance Validation**

The system shall compare the invoice unit price against the PO unit price. An absolute price difference of up to 2% of the PO unit price is permitted, inclusive. If the PO unit price is zero, the invoice unit price must also be zero. Use decimal arithmetic for all monetary calculations.

**BR-007: Invoice Amount Calculation**

The system shall calculate the invoice subtotal as the sum of billed quantity multiplied by invoice unit price across all invoice lines. Round the subtotal to two decimal places using half-up rounding. Taxes and additional charges are excluded.

**BR-008: Reconciliation Decision**

An invoice shall be marked MATCHED only if every applicable validation succeeds. Otherwise, mark it EXCEPTION and return all independently identifiable exception reasons, such as DUPLICATE_INVOICE, PO_NOT_APPROVED, SUPPLIER_MISMATCH, QUANTITY_EXCEEDED or PRICE_TOLERANCE_EXCEEDED.

**BR-009: Approval Routing**

Every MATCHED invoice with a subtotal of INR 1,00,000 or less shall be routed to the AP_REVIEW queue. A matched invoice above INR 1,00,000 shall be routed to the FINANCE_CONTROLLER queue. Exception invoices shall be routed to the EXCEPTION_REVIEW queue. Routing is not payment authorization.

**BR-010: Reconciliation Report**

The system shall produce a JSON report containing each invoice identity, status, subtotal when calculable, approval queue and exception reasons. The report shall summarize the total number of invoices, matched invoices, exceptions and matched invoice value.

### Non-Functional Requirements

- Use Python 3.11 and the Python standard library only.
- Provide a command-line interface accepting an input JSON path and an output report path.
- Produce deterministic reconciliation results for identical input and preserve the original source records.
- Process each invoice independently and provide meaningful validation errors without silently dropping records.
- Require no external database, ERP credentials or network connectivity.
- Provide automated unit tests for successful matching, duplicates, partial receipts, cumulative quantity allocation, price tolerance boundaries, invalid data and approval threshold boundaries.
