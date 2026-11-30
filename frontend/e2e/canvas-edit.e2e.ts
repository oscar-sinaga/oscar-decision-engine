import { expect, test } from '@playwright/test';

const API = process.env.OSCAR_API_BASE_URL ?? 'http://localhost:8000';

test('canvas edit, simulation evidence, and checker inbox share a saved revision', async ({
	page,
	request,
	browser,
	baseURL
}) => {
	const login = await request.post(`${API}/v1/auth/login`, {
		data: { username: 'riskanalyst', password: 'OscarDemo123!' }
	});
	expect(login.ok()).toBeTruthy();
	const { access_token } = (await login.json()) as { access_token: string };
	const headers = { Authorization: `Bearer ${access_token}` };
	const created = await request.post(`${API}/v1/strategies`, {
		headers,
		data: {
			strategy_code: `CANVAS_${Date.now()}`,
			name: 'Canvas acceptance',
			product_type: 'MOTOR_LEASEBACK',
			segment: 'CANVAS_ACCEPTANCE'
		}
	});
	expect(created.ok()).toBeTruthy();
	const { id, strategy_code } = (await created.json()) as { id: string; strategy_code: string };
	const draft = await request.post(`${API}/v1/strategies/${id}/versions`, {
		headers,
		data: { steps: [{ order: 1, type: 'CALCULATION', name: 'Loan ratios' }] }
	});
	expect(draft.ok()).toBeTruthy();

	await page.setViewportSize({ width: 400, height: 800 });
	await page.goto('/login');
	await page.getByLabel('Username').fill('riskanalyst');
	await page.getByLabel('Password').fill('OscarDemo123!');
	await page.getByRole('button', { name: 'Sign in' }).click();
	await page.waitForURL('**/dashboard');
	await page.goto(`/strategies/${id}`);

	const canvas = page.getByTestId('strategy-flow-canvas');
	await expect(canvas).toBeVisible();
	expect((await canvas.boundingBox())!.width).toBeGreaterThan(300);
	await expect(canvas.getByText('Start', { exact: true }).last()).toBeVisible();
	await page.getByRole('button', { name: 'Find steps' }).click();
	await page.getByLabel('Search steps').fill('Loan ratios');
	await page.getByRole('button', { name: /Loan ratios/ }).click();

	const ltv = page.getByRole('checkbox', { name: 'loan.ltv', exact: true });
	await expect(ltv).not.toBeChecked();
	await ltv.check();
	await expect(page.getByTestId('draft-state')).toHaveText('Unsaved logic changes');
	await page.getByRole('button', { name: 'Undo', exact: true }).click();
	await expect(ltv).not.toBeChecked();
	await page.getByRole('button', { name: 'Redo', exact: true }).click();
	await expect(ltv).toBeChecked();
	await page.getByRole('button', { name: 'Save draft' }).click();
	await expect(page.getByTestId('draft-state')).toHaveText('Draft saved');

	const nodes = canvas.locator('.svelte-flow__node');
	await expect(nodes).toHaveCount(3);
	await page.getByRole('button', { name: 'Inspect next connection' }).click();
	await page.getByLabel('Step to insert').selectOption('CONDITION');
	await page.getByRole('button', { name: 'Insert into connection' }).click();
	await expect(nodes).toHaveCount(4);
	await expect(canvas.getByText('TRUE', { exact: true }).first()).toBeVisible();
	await page.getByRole('button', { name: 'Undo', exact: true }).click();
	await expect(nodes).toHaveCount(3);
	await expect(page.getByTestId('draft-state')).toHaveText('Draft saved');

	await page.reload();
	await page.getByRole('button', { name: 'Find steps' }).click();
	await page.getByRole('button', { name: /Loan ratios/ }).click();
	await expect(ltv).toBeChecked();
	await page.getByRole('button', { name: /Test and inspect strategy/ }).click();
	await page.getByLabel('Synthetic application JSON').fill(
		JSON.stringify({
			application_id: 'CANVAS-TEST',
			product_type: 'MOTOR_LEASEBACK',
			segment: 'CANVAS_ACCEPTANCE',
			loan: { requested_amount: 60 },
			vehicle: { appraisal_value: 100 }
		})
	);
	await page.getByRole('combobox', { name: 'Expected decision' }).selectOption('MANUAL_REVIEW');
	await page.getByRole('button', { name: 'Run saved revision' }).click();
	await expect(page.getByRole('button', { name: /Loan ratios/ })).toBeVisible();
	await page.getByRole('button', { name: /Loan ratios/ }).click();
	await expect(page.getByText(/0\.6/)).toBeVisible();
	await page.getByRole('button', { name: 'Attach to approval' }).click();
	await page.getByText('Approval', { exact: true }).click();
	const simulation = page.getByLabel('Simulation evidence ID');
	await expect(simulation).toHaveValue(/^SIM-/);
	const simulationId = await simulation.inputValue();
	await page.getByRole('button', { name: 'Submit', exact: true }).click();
	await expect(page.getByText(/pending approval/i).first()).toBeVisible();

	const checker = await browser.newPage({ baseURL });
	try {
		await checker.goto('/login');
		await checker.getByLabel('Username').fill('riskmanager');
		await checker.getByLabel('Password').fill('OscarDemo123!');
		await checker.getByRole('button', { name: 'Sign in' }).click();
		await expect(checker.getByTestId('main-nav')).toBeVisible();
		await checker.goto('/admin');
		const requestCard = checker.locator('article', { hasText: strategy_code });
		await requestCard.getByRole('link', { name: 'Simulation ' + simulationId }).click();
		await expect(checker.getByRole('heading', { name: simulationId })).toBeVisible();
		await expect(checker.getByRole('heading', { name: 'Expected', exact: true })).toBeVisible();
		await expect(checker.getByRole('heading', { name: 'Actual', exact: true })).toBeVisible();
	} finally {
		await checker.close();
	}
});

test('an analyst copies a rule set and previews a scorecard boundary', async ({ page }) => {
	await page.goto('/login');
	await page.getByLabel('Username').fill('riskanalyst');
	await page.getByLabel('Password').fill('OscarDemo123!');
	await page.getByRole('button', { name: 'Sign in' }).click();
	await page.waitForURL('**/dashboard');

	await page.goto('/rule-sets');
	const ruleSet = page.getByRole('combobox', { name: 'Rule set', exact: true });
	const affordability = ruleSet.getByRole('option', { name: /AFFORDABILITY_STANDARD/ });
	await expect(affordability).toHaveCount(1);
	await ruleSet.selectOption((await affordability.getAttribute('value'))!);
	const ordered = page.getByRole('list', { name: 'Rule execution order' });
	const first = await ordered.getByRole('listitem').first().innerText();
	await ordered.getByRole('button', { name: 'Move down' }).first().click();
	await expect(ordered.getByRole('listitem').first()).not.toHaveText(first);
	const code = `CANVAS_SET_${Date.now()}`;
	await page.getByLabel('New code').fill(code);
	await page.getByRole('button', { name: 'Create rule set' }).click();
	await expect(ruleSet.locator('option:checked')).toContainText(code);

	await page.goto('/scorecards');
	const scorecard = page.getByRole('combobox', { name: 'Scorecard', exact: true });
	await expect(scorecard.getByRole('option', { name: /MOTOR_SCORECARD/ })).toHaveCount(1);
	await scorecard.selectOption('');
	await page.getByLabel('Code', { exact: true }).fill(`CANVAS_SCORE_${Date.now()}`);
	await page.getByLabel('Name', { exact: true }).fill('Canvas score band');
	const score = page.getByRole('spinbutton', { name: 'Preview score' });
	await score.fill('649.99');
	await expect(page.getByText('Grade E', { exact: true })).toBeVisible();
	await score.fill('650');
	await expect(page.getByText('Grade B', { exact: true })).toBeVisible();
	await page.getByRole('button', { name: 'Create scorecard' }).click();
	await expect(scorecard.locator('option:checked')).toContainText('Canvas score band');
});
