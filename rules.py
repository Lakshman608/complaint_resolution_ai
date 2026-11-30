"""Small business rules in one place. No configuration framework."""
REGULATION_MAPPING = {
    'Credit card': 'Regulation Z',
    'Checking or savings account': 'Regulation E',
    'Money transfer, virtual currency, or money service': 'Regulation E',
}

# Actual product/issue combinations in data/D1.csv.
TAXONOMY = {
    'Credit card': [
        'Advertising and marketing, including promotional offers', 'Closing your account',
        'Fees or interest', 'Getting a credit card', 'Incorrect information on your report',
        'Other features, terms, or problems', 'Problem when making payments',
        "Problem with a company's investigation into an existing problem",
        'Problem with a purchase shown on your statement', 'Struggling to pay your bill', 'Trouble using your card',
    ],
    'Checking or savings account': [
        'Closing an account', 'Managing an account', 'Opening an account',
        'Problem caused by your funds being low', 'Problem with a lender or other company charging your account',
    ],
    'Money transfer, virtual currency, or money service': [
        'Confusing or misleading advertising or marketing', 'Confusing or missing disclosures',
        'Fraud or scam', 'Lost or stolen money order', 'Money was not available when promised',
        'Other transaction problem', 'Unauthorized transactions or other transaction problem',
    ],
}
DEADLINE_RULES = {
    '1005.11(c)(1)': {'type': 'business_days', 'days': 10, 'regulation': 'Regulation E'},
    '1005.11(c)(3)(i)': {'type': 'business_days', 'days': 20, 'regulation': 'Regulation E'},
    '1005.11(c)(2)': {'type': 'calendar_days', 'days': 45, 'regulation': 'Regulation E'},
    '1005.11(c)(3)(ii)': {'type': 'calendar_days', 'days': 90, 'regulation': 'Regulation E'},
    '1026.13(c)(1)': {'type': 'calendar_days', 'days': 30, 'regulation': 'Regulation Z'},
    '1026.13(c)(2)': {'type': 'billing_cycles', 'days': 90, 'regulation': 'Regulation Z'},
}
