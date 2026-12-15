import { test, expect, type Page } from '@playwright/test'

// Verkauf ist per ENABLE_BILLING schaltbar — Kauf-UI nur, wenn er an ist.
async function billing(page: Page, enabled: boolean) {
  await page.route('**/api/v1/billing/config', (r) =>
    r.fulfill({ status: 200, json: { enabled } }),
  )
}

test.describe('Purchase Flow', () => {
  test('while selling is off, pricing shows no checkout and says coming soon', async ({ page }) => {
    await billing(page, false)
    await page.goto('/pricing')

    await expect(page.getByText(/starten bald/)).toBeVisible()
    await expect(page.locator('button:has-text("Jetzt starten")')).toHaveCount(0)
    await expect(page.getByRole('checkbox', { name: /widerrufsrecht/i })).toHaveCount(0)
  })

  test('pricing page CTA buttons are visible and clickable', async ({ page }) => {
    await billing(page, true)
    await page.goto('/pricing')

    // All "Jetzt starten" buttons should be visible (one per plan)
    const ctaButtons = page.locator('button:has-text("Jetzt starten")')
    await expect(ctaButtons.first()).toBeVisible()
    const count = await ctaButtons.count()
    expect(count).toBeGreaterThanOrEqual(1)
  })

  test('anonymous subscribe CTA sends the visitor to login', async ({ page }) => {
    // Vorher verschluckte ein .catch jeden Fehler — der Test war immer grün.
    await billing(page, true)
    await page.goto('/pricing')
    await page.getByRole('checkbox', { name: /widerrufsrecht/i }).check()
    const monthly = page.locator('button:has-text("Jetzt starten")').nth(1)
    await expect(monthly).toBeVisible()
    await monthly.click()
    await expect(page).toHaveURL(/\/login\?redirect=%2Fpricing/)
  })

  test('FAQ accordion items expand on click', async ({ page }) => {
    await page.goto('/pricing')

    // Click the first FAQ question
    const firstQuestion = page.getByText(/Kann ich kündigen/)
    await expect(firstQuestion).toBeVisible()
    await firstQuestion.click()

    // After clicking, the answer should be visible
    await expect(
      page.getByText(/jederzeit ohne Mindestlaufzeit/)
    ).toBeVisible({ timeout: 3000 })
  })

  test('pricing page shows 14 day free trial mention', async ({ page }) => {
    await page.goto('/pricing')
    await expect(page.getByText(/14 Tage/)).toBeVisible()
  })

  test('pricing page shows jährlich savings amount', async ({ page }) => {
    await page.goto('/pricing')
    // The yearly plan should show the price anchor
    await expect(page.getByText('99 €', { exact: true })).toBeVisible()
  })
})
