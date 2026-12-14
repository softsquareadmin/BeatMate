# Admin navigation

Admins land on Configurations after login. The main navigation is Configurations, Business Knowledge, Recent Sessions, Analytics, then Administration. Sales navigation is unchanged.

Administration contains Platform Administration, Model Test and Usage as subpages. Only the selected subpage renders, so opening the workspace does not eagerly fetch usage or run model tests. Existing subpage forms, actions and caches are reused. The selected subpage is remembered when moving between main pages, and temporary model-test results remain in the current Streamlit session.

Existing navigation state pointing to Platform Administration, Model Test or Usage moves to the corresponding Administration subpage. Signing out clears navigation and session state as before. The workspace checks the selected admin role before rendering any subpage.
