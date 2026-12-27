# Business Requirement Document (BRD)

## Loan Management and Eligibility Assessment System

| Document Information | Details |
|---|---|
| Project Name | Loan Management System |
| Document Version | 1.0 |
| Document Status | Draft for Review |
| Business Domain | Banking and Financial Services |
| Application Type | Python Command-Line Application |
| Target Users | Loan Applicants and Loan Officers |

## 1. Executive Summary

The Loan Management System is designed to automate the initial eligibility assessment of personal loan applicants. The system will evaluate applicant information against predefined business rules and provide an immediate eligibility decision.

Currently, manual loan eligibility assessment requires loan officers to review applicant details, validate financial information, apply business rules, and calculate estimated monthly repayments. This process can be time-consuming and may lead to inconsistent decisions or calculation errors.

The proposed application will standardize the eligibility assessment process by implementing clearly defined validation and decision-making rules. It will also calculate the Equated Monthly Instalment (EMI), total repayment amount, and total interest payable for eligible applicants.

The system is intended to serve as a lightweight, standalone application demonstrating automated loan assessment without requiring external databases, banking services, or third-party credit verification platforms.

## 2. Business Objectives

The primary objectives of the proposed system are:

- Automate the preliminary personal loan eligibility assessment process.
- Reduce manual effort involved in reviewing applicant information.
- Apply consistent eligibility criteria to all applicants.
- Provide transparent reasons for loan rejection.
- Calculate accurate monthly repayment estimates.
- Reduce errors associated with manual financial calculations.
- Ensure that invalid applicant information is identified before eligibility assessment.
- Provide a simple and understandable interface for users.
- Support automated verification through unit testing.
- Maintain a modular structure that allows future business rule modifications.

The application shall provide preliminary eligibility assessment only. Its output shall not represent an actual loan approval or financial commitment from a bank.

## 3. Project Scope

### 3.1 In Scope

The following capabilities are included within the current project scope:

- Collection of applicant information.
- Validation of applicant input.
- Age eligibility assessment.
- Monthly income eligibility assessment.
- Credit score eligibility assessment.
- Requested loan amount validation.
- Loan repayment tenure validation.
- Loan eligibility decision.
- Generation of rejection reasons.
- EMI calculation.
- Calculation of total interest payable.
- Calculation of total repayment amount.
- Presentation of assessment results.
- Error handling.
- Automated unit testing.

### 3.2 Out of Scope

The following capabilities are excluded from the current implementation:

- Integration with banking systems.
- Real-time credit bureau verification.
- Aadhaar or PAN verification.
- Customer identity verification.
- Document upload and processing.
- Actual loan disbursement.
- Payment gateway integration.
- Collection of processing fees.
- Loan account management.
- Loan repayment tracking.
- External database integration.
- Web and mobile application development.
- Cloud deployment.
- User registration and authentication.

## 4. Business Stakeholders

| Stakeholder | Responsibility |
|---|---|
| Loan Applicant | Provides personal and financial information |
| Loan Officer | Reviews preliminary eligibility results |
| Business Analyst | Defines and maintains business requirements |
| Development Team | Implements application functionality |
| Quality Assurance Team | Validates business rules and application behavior |
| Business Owner | Reviews and approves eligibility policies |

## 5. Functional Requirements

### BR-001: Applicant Details Collection

The system shall accept the following applicant information:

- Applicant age in completed years.
- Monthly income in Indian Rupees.
- Requested loan amount in Indian Rupees.
- Applicant credit score.
- Requested loan tenure in months.

All five input fields shall be mandatory.

The application shall accept monetary values as numeric values. Age, credit score, and loan tenure shall be accepted as whole numbers.

The collected information shall be passed to the validation component before performing eligibility assessment.

### BR-002: Age Eligibility Validation

The system shall assess the applicant's age against the minimum and maximum permitted age limits.

The minimum eligible age shall be 21 years.

The maximum eligible age shall be 60 years.

Both boundary values shall be included in the eligible range.

Applicants below 21 years or above 60 years shall be considered ineligible.

Zero, negative, fractional, and non-numeric age values shall be treated as invalid input.

### BR-003: Monthly Income Validation

The system shall validate the applicant's monthly income.

The minimum qualifying monthly income shall be INR 25,000.

Applicants with a monthly income equal to or greater than INR 25,000 shall satisfy the income eligibility condition.

Applicants with positive monthly income below INR 25,000 shall fail the income eligibility condition.

Zero, negative, missing, and non-numeric income values shall be treated as invalid input.

The system shall not perform external verification of the income declared by the applicant.

### BR-004: Credit Score Validation

The system shall accept a whole-number credit score between 300 and 900, inclusive.

The minimum qualifying credit score shall be 700.

Applicants with a credit score between 700 and 900, inclusive, shall satisfy the credit score eligibility condition.

Applicants with a valid credit score below 700 shall be considered ineligible based on credit score.

Credit scores below 300 or above 900 shall be treated as invalid input.

The application shall rely on the credit score provided by the applicant and shall not connect to an external credit bureau.

### BR-005: Loan Amount Validation

The system shall validate the requested personal loan amount.

The minimum permitted loan amount shall be INR 50,000.

The maximum permitted loan amount shall be INR 10,00,000.

Loan amounts within the permitted range, including the minimum and maximum boundaries, shall satisfy the loan amount eligibility condition.

Positive loan amounts outside this range shall fail the loan amount eligibility condition.

Zero and negative loan amounts shall be treated as invalid input.

The requested loan amount shall not be automatically adjusted by the application.

### BR-006: Loan Tenure Validation

The system shall accept the requested loan repayment tenure in months.

The minimum permitted tenure shall be 12 months.

The maximum permitted tenure shall be 60 months.

Both minimum and maximum tenure values shall be included in the eligible range.

Positive whole-number tenures outside this range shall fail the tenure eligibility condition.

Zero, negative, fractional, and non-numeric tenure values shall be treated as invalid input.

### BR-007: Loan Eligibility Decision

The system shall evaluate eligibility only after all mandatory inputs have passed input validation.

The applicant shall be considered eligible only when all the following conditions are satisfied:

- Age is within the permitted range.
- Monthly income meets the minimum requirement.
- Credit score meets the minimum requirement.
- Requested loan amount is within the permitted range.
- Requested tenure is within the permitted range.

If any eligibility condition is not satisfied, the applicant shall be considered ineligible.

The system shall not override a failed eligibility condition based on the applicant's performance against another condition.

For example, a high monthly income shall not compensate for an insufficient credit score.

The eligibility decision shall be deterministic for identical applicant inputs.

### BR-008: EMI Calculation

The system shall calculate the Equated Monthly Instalment for eligible applicants using a fixed annual interest rate of 10%.

The EMI calculation shall use the standard reducing-balance loan formula:

EMI = P × r × (1 + r)^n / ((1 + r)^n − 1)

Where:

- P represents the requested loan principal.
- r represents the monthly interest rate expressed as a decimal.
- n represents the repayment tenure in months.

The monthly interest rate shall be calculated by dividing the annual interest rate by 12 and converting the percentage into a decimal.

The calculated EMI shall be displayed with two decimal places.

The EMI calculation shall not be performed for invalid or ineligible loan applications.

### BR-009: Total Repayment and Interest Calculation

The system shall calculate the total repayment amount for eligible loan applicants.

Total repayment shall be calculated by multiplying the unrounded monthly EMI by the loan tenure.

Total interest payable shall be calculated by subtracting the original loan principal from the total repayment amount.

Both values shall be displayed in Indian Rupees with two decimal places.

Intermediate calculation precision shall be maintained to minimize rounding errors.

The calculated repayment amount shall not include taxes, processing fees, insurance, or additional banking charges.

### BR-010: Rejection Reason Generation

The system shall provide meaningful rejection reasons when an applicant fails one or more eligibility conditions.

The system shall evaluate all applicable eligibility conditions before returning the rejection result.

If multiple eligibility conditions fail, all failed conditions shall be included in the result.

Examples of rejection reasons include:

- Applicant age is outside the permitted eligibility range.
- Monthly income is below the minimum required amount.
- Credit score is below the qualifying threshold.
- Requested loan amount is outside the permitted range.
- Requested loan tenure is outside the permitted range.

The system shall not display an EMI estimate for rejected applicants.

### BR-011: Input Validation and Error Handling

The application shall validate mandatory inputs before business rule evaluation.

The following input conditions shall be handled:

- Missing input.
- Empty input.
- Non-numeric input in numeric fields.
- Negative or zero values where prohibited.
- Fractional values in whole-number fields.
- Non-finite numeric values, including NaN and infinity.
- Credit scores outside the supported input domain.

Leading and trailing whitespace around an otherwise valid numeric input may be ignored.

The system shall provide a clear error message identifying the invalid input field.

Invalid input errors shall be distinguished from valid applications that fail eligibility conditions.

The system shall not generate an eligibility decision or perform financial calculations when any mandatory input is invalid.

### BR-012: Assessment Result Presentation

The system shall display the final assessment result in a readable format.

For an eligible applicant, the output shall contain:

- Eligibility status.
- Applicant age.
- Monthly income.
- Credit score.
- Approved-for-assessment loan amount.
- Loan repayment tenure.
- Annual interest rate.
- Estimated monthly EMI.
- Estimated total repayment amount.
- Estimated total interest payable.

For an ineligible applicant, the output shall contain the eligibility status and all applicable rejection reasons.

For invalid input, the output shall contain a validation error describing the affected field.

The system shall clearly identify all financial amounts as estimates.

### BR-013: Command-Line Interface

The application shall provide a command-line interface through which users can enter applicant information.

The command-line interface shall prompt for all mandatory inputs using descriptive labels.

The application shall present the assessment result after processing the supplied inputs.

The application shall support execution through an `app.py` entry point.

The application shall handle expected input errors gracefully without displaying an unhandled Python traceback.

The current implementation shall support one assessment per execution.

## 6. Business Rules

The following table defines the business rules applied by the eligibility assessment engine.

| Rule ID | Rule | Condition |
|---|---|---|
| RULE-001 | Minimum age | 21 years |
| RULE-002 | Maximum age | 60 years |
| RULE-003 | Minimum monthly income | INR 25,000 |
| RULE-004 | Minimum qualifying credit score | 700 |
| RULE-005 | Maximum valid credit score | 900 |
| RULE-006 | Minimum loan amount | INR 50,000 |
| RULE-007 | Maximum loan amount | INR 10,00,000 |
| RULE-008 | Minimum repayment tenure | 12 months |
| RULE-009 | Maximum repayment tenure | 60 months |
| RULE-010 | Annual interest rate | Fixed at 10% |
| RULE-011 | Eligibility decision | All eligibility conditions must pass |
| RULE-012 | Financial calculation | Eligible applicants only |

All minimum and maximum eligibility boundaries are inclusive.

The listed thresholds constitute fictional business policies for this application and shall not be interpreted as actual banking regulations.

The application shall not introduce additional eligibility criteria such as existing debt, employment history, collateral, or debt-to-income ratio.

## 7. Business Process Workflow

The loan assessment process shall follow the sequence below:

1. The user starts the application.
2. The application requests applicant information.
3. The user enters all mandatory input values.
4. The application performs input validation.
5. If invalid information is detected, an error message is returned and the assessment is stopped.
6. If all inputs are valid, the application evaluates the eligibility criteria.
7. All failed eligibility conditions are collected.
8. If one or more conditions fail, the application returns an ineligible decision with rejection reasons.
9. If all conditions pass, the application returns an eligible decision.
10. The application calculates EMI, total repayment, and total interest.
11. The application displays the final assessment summary.
12. The application terminates after completing the assessment.

## 8. Non-Functional Requirements

### NFR-001: Technology Compatibility

The application shall be developed using Python 3.11.

Only Python standard library modules shall be used.

The application shall not depend on external Python packages, application servers, or databases.

### NFR-002: Maintainability

The application shall separate input validation, eligibility assessment, financial calculation, and output presentation into logically organized functions or modules.

Business rule thresholds shall be stored as clearly named constants rather than unnecessarily duplicated throughout the source code.

Function and variable names shall be descriptive and follow standard Python naming conventions.

### NFR-003: Reliability

The application shall produce consistent results for identical valid inputs.

Expected invalid input conditions shall be handled gracefully.

The application shall not return a successful eligibility decision when any mandatory business rule has failed.

### NFR-004: Performance

The application shall perform eligibility assessment and financial calculations locally.

The application shall not introduce artificial delays or unnecessary external network calls.

Assessment and calculation logic shall remain lightweight and suitable for execution on a standard personal computer.

### NFR-005: Usability

Input prompts and result messages shall be understandable to users without technical expertise.

Error messages shall identify the relevant field and explain the expected input where appropriate.

Financial values shall be presented consistently using Indian Rupees.

### NFR-006: Data Privacy

The application shall process applicant information in memory during execution.

Applicant information shall not be transmitted to external systems or permanently stored on disk.

The application shall not collect unnecessary personally identifiable information.

### NFR-007: Testability

The core eligibility and financial calculation functions shall be independently testable without requiring interactive command-line input.

Automated tests shall be written using Python's standard `unittest` framework.

Tests shall cover successful assessments, rejected applications, invalid inputs, boundary conditions, multiple simultaneous rejection reasons, and financial calculation accuracy.

## 9. Illustrative Business Scenarios

The following scenarios illustrate expected system behavior. They are examples derived from the requirements and do not introduce additional business rules.

### Scenario 1: Fully Eligible Applicant

| Input | Value |
|---|---|
| Age | 30 years |
| Monthly Income | INR 50,000 |
| Credit Score | 780 |
| Loan Amount | INR 1,00,000 |
| Loan Tenure | 12 months |

Expected result: Eligible.

The estimated monthly EMI shall be approximately INR 8,791.59 at the fixed annual interest rate of 10%.

Total repayment and total interest shall also be displayed.

### Scenario 2: Applicant Below Minimum Age

| Input | Value |
|---|---|
| Age | 20 years |
| Monthly Income | INR 60,000 |
| Credit Score | 800 |
| Loan Amount | INR 2,00,000 |
| Loan Tenure | 24 months |

Expected result: Ineligible due to age.

### Scenario 3: Insufficient Monthly Income

An applicant aged 35 years has a monthly income of INR 20,