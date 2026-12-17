const { test } = require('node:test');
const assert = require('node:assert/strict');
const { chromium } = require(process.env.PLAYWRIGHT_MODULE || 'playwright');
const base = process.env.HM_PREVIEW_URL || 'http://127.0.0.1:18012';

test('categories scope memory, projects and communication and survive reload', { timeout: 60000 }, async () => {
  const browser = await chromium.launch({ headless: true, ...(process.env.BROWSER_EXE ? {executablePath: process.env.BROWSER_EXE} : {}) });
  try {
    const page = await browser.newPage();
    page.setDefaultTimeout(5000);
    const errors = [];
    page.on('pageerror', e => errors.push(e.message));
    await page.goto(base + '/#memory');
    const selector = page.getByLabel('Work category', { exact: true });
    await selector.waitFor();
    assert.deepEqual(await selector.locator('option').allTextContents(), ['All', 'Personal', 'Climate Central', 'Needs classification']);
    await selector.selectOption('personal');
    await page.getByText('Personal fixture memory', {exact: true}).waitFor();
    assert.equal(await page.getByText('Climate Central fixture memory', {exact: true}).count(), 0);
    await page.reload();
    await page.getByText('Personal fixture memory', {exact: true}).waitFor();
    assert.equal(await selector.inputValue(), 'personal');
    await page.getByRole('link', {name: 'Projects', exact: true}).click();
    await page.getByRole('heading', {name: 'Personal fixture', exact: true}).waitFor();
    assert.equal(await page.getByRole('heading', {name: 'Climate Central fixture', exact: true}).count(), 0);
    await selector.selectOption('climate_central');
    await page.getByRole('heading', {name: 'Climate Central fixture', exact: true}).waitFor();
    await page.getByRole('link', {name: 'Communication', exact: true}).click();
    await page.getByText('Climate Central fixture communication', {exact: true}).waitFor();
    assert.equal(await page.getByText('Personal fixture communication', {exact: true}).count(), 0);
    await selector.selectOption('unclassified');
    await page.getByText('Unknown fixture communication', {exact: true}).waitFor();
    const note = page.getByLabel('Message category', {exact: true});
    await note.selectOption('personal');
    await page.getByRole('button', {name:'Save category', exact: true}).click();
    await page.getByText('No messages in this observed window.', {exact:true}).waitFor();
    await selector.selectOption('');
    await page.getByText('Personal fixture communication', {exact:true}).waitFor();
    await page.getByText('Climate Central fixture communication', {exact:true}).waitFor();
    await page.getByText('Unknown fixture communication', {exact:true}).waitFor();
    assert.deepEqual(errors, []);
    if (process.env.HM_SCREENSHOT) await page.screenshot({path:process.env.HM_SCREENSHOT, fullPage:true});
  } finally { await browser.close(); }
});

test('project category editing and filtered dependency map work in the real dashboard', { timeout: 60000 }, async () => {
  const browser = await chromium.launch({headless:true, ...(process.env.BROWSER_EXE ? {executablePath:process.env.BROWSER_EXE} : {})});
  try {
    const page = await browser.newPage(); page.setDefaultTimeout(5000);
    const errors=[]; page.on('pageerror', e=>errors.push(e.message));
    await page.goto(base+'/#projects');
    await page.getByRole('button', {name:'New project',exact:true}).click();
    const title=`<b>Reviewed categories ${Date.now()}</b>`;
    await page.getByLabel('Project name',{exact:true}).fill(title);
    await page.getByLabel('What should this achieve?',{exact:true}).fill('Test categories without changing production');
    await page.getByLabel('New project category',{exact:true}).selectOption('personal');
    await page.getByRole('button',{name:'Save',exact:true}).click();
    await page.getByRole('heading',{name:title,exact:true}).waitFor();
    assert.equal(await page.locator('h2 b').count(),0);
    await page.getByLabel('Project category',{exact:true}).selectOption('climate_central');
    await page.getByRole('button',{name:'Save project category',exact:true}).click();
    await page.getByRole('heading',{name:title,exact:true}).waitFor();
    const board=(await (await page.request.get(base+'/api/work')).json());
    const project=board.projects.find(p=>p.title===title);
    assert.equal(project.category,'climate_central');
    const parent=await (await page.request.post(base+`/api/work/projects/${project.id}/tasks`,{data:{title:'Personal prerequisite',acceptance:'Review evidence'}})).json();
    await page.request.post(base+`/api/work/tasks/${parent.id}/category`,{data:{category:'personal',expected_revision:parent.revision}});
    await page.request.post(base+`/api/work/projects/${project.id}/tasks`,{data:{title:'CC dependent',acceptance:'Review result',dependencies:[parent.id]}});
    await page.getByLabel('Work category',{exact:true}).selectOption('climate_central');
    await page.getByLabel('Project',{exact:true}).selectOption(project.id);
    await page.getByRole('button',{name:'Dependency map',exact:true}).click();
    await page.getByRole('group',{name:'Task dependencies. Arrows point from prerequisite to dependent task.',exact:true}).waitFor();
    assert.equal(await page.getByText('Could not load this view:',{exact:false}).count(),0);
    assert.deepEqual(errors,[]);
  } finally {await browser.close();}
});
