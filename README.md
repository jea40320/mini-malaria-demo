Demo Charity Data Hub

A small demo of data capture screens, a flexible partner-file importer and coverage reports for a fictional net distribution project in Malawi. Live demo: https://janetarchibald.pythonanywhere.com

It's only an illustration/sketch - it uses generated data, and covers only a tiny fraction of what a real net distribution programme would involve. I'm just building it for fun and to demonstrate the kind of data capture, import handling and reporting I enjoy designing. I'm now working on the forms and imports currently marked 'out of scope' on the live version.

What it does:

- Household registration through a mobile-friendly form.
- Partner CSV imports: since in the real world data is often messy this
tool tries to be flexible - it matches different column headings, corrects known
misspellings, suggests close village names within the relevant district and flags
problems to fix. It also tidies and standardises data. An input file spec (template
and format notes) are provided but it's not compulsory to get data into that
format before importing. Each row is stored just as the partner originally sent
it too.
- Data quality screen for any problems eg unmatched villages.
- Reports: household and net coverage, delivery waiting times, 9-month
follow-up visits, and district maps.

To try it out:

On the Import Data page, choose "Try it with a sample file". You can also
use your own CSV with made-up details. Please don't upload real people's
information.

About the data:

Demo Charity is fictional, and its households and programme activity are
invented. Map population and malaria figures come from public datasets
(see the sources shown on the maps). This is a personal project, not
affiliated with or endorsed by any charity.

Built with Python, Flask, SQLite and SQL, HTML, CSS and JavaScript, Chart.js and Leaflet.

Not included:

A real system would also need loads of other things including user logins and roles, recording of distributions and follow-up visits, offline data capture in the field, fuller duplicate checks, and automated tests and backups.
