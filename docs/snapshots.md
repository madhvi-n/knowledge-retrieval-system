# Screenshots

What the app looks like. The images were taken locally with a small sample document, so the model names and
numbers you see (for example `gemini-3.5-flash-lite`, "5 passages") come from that setup and are not defaults you
must use. See [Configure](../README.md#configure) for the model settings.

## Light theme

### Sign in
![Sign in](images/login.png)

### Ask
The empty Ask page, with suggested questions and the collection scope in the composer.

![Ask page](images/ask-page.png)

An answer with its citations. The Sources panel lists the passages used, in final order or before reranking, with
each passage's score and whether the answer cited it.

![An answer with the Sources panel open](images/ask-page-chat-sources.png)

A second question in the same conversation, with the conversation list on the left.

![A follow-up question with its sources](images/ask-page-query-docs.png)

The same page with the Sources panel closed (use the Sources button to bring it back).

![The Ask page with Sources closed](images/ask-page-tab-with-sources-toggled.png)

### Documents
Editors add files to a collection and watch each one go through reading, splitting, embedding and saving until it
is Ready. The panel at the bottom explains how a document becomes searchable.

![Documents page](images/add-documents-page.png)

### Settings (admins)
Answer model, embedding model, passage size and the retrieval settings, each with its default and allowed range.

![Settings page](images/settings-page.png)

### Account
Change password, two-step codes, and the devices you are signed in on. The device addresses are blurred.

![Account page](images/account-page.png)

## Dark theme

The theme follows your device, and the button in the sidebar overrides it.

![Ask page, dark](images/dark-theme/ask-page.png)

![An answer with the Sources panel open, dark](images/dark-theme/ask-page-chat-with-sources.png)

![The Ask page with Sources closed, dark](images/dark-theme/ask-page-sources-toggled.png)

![Documents page, dark](images/dark-theme/add-documents-page.png)

![Account page, dark](images/dark-theme/accounts-page.png)
