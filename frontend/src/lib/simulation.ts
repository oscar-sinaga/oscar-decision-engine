export const SIMULATION_DECISIONS = [
	'APPROVE',
	'APPROVE_WITH_CONDITION',
	'REJECT',
	'MANUAL_REVIEW',
	'REQUEST_ADDITIONAL_DOCUMENT',
	'FRAUD_INVESTIGATION',
	'ERROR'
];

const evidenceIssueLabels: Record<string, string> = {
	TARGET_CONTEXT_MISMATCH: 'The application product or segment differs from the strategy.',
	EXPECTED_OUTCOME_REQUIRED: 'Choose the expected outcome for each case.',
	EXPECTATION_MISMATCH: 'The actual outcome differs from the expectation.',
	UNEXPECTED_ERROR: 'A case ended in an unexpected error.',
	UNEXPECTED_RUNTIME_ERROR: 'A step failed during a case with an automatic outcome.',
	SUCCESSFUL_CASE_REQUIRED: 'Include at least one successful case that matches its expectation.'
};

export function explainEvidenceIssue(code: string): string {
	return evidenceIssueLabels[code] ?? code.replaceAll('_', ' ').toLowerCase();
}
