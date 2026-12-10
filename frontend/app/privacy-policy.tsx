import React from 'react';
import { AmbientGlow } from '../src/components/AmbientGlow';
import {
  View,
  Text,
  StyleSheet,
  ScrollView,
  TouchableOpacity,
  ImageBackground,
  Linking,
} from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';
import { Ionicons } from '@expo/vector-icons';
import { router } from 'expo-router';
import { useTranslation, useLanguageStore } from '../src/i18n';
import { ScreenEnter } from '../src/components';
import { COLORS, withAlpha } from '../src/theme/colors';

const BACKGROUND_IMAGE = 'https://images.unsplash.com/photo-1571161535093-e7642c4bd0c8?crop=entropy&cs=srgb&fm=jpg&ixid=M3w4NjAzMjh8MHwxfHNlYXJjaHwzfHxjYWxtJTIwbmF0dXJlJTIwbGFuZHNjYXBlfGVufDB8fHxibHVlfDE3Njk3OTQ3ODF8MA&ixlib=rb-4.1.0&q=85';

export default function PrivacyPolicyScreen() {
  const { language } = useLanguageStore();
  
  // NOTE: no support domain/email exists yet - once the app has its own
  // domain, add a real contact address to the "Контакт"/"Contact" section
  // below instead of the in-app-only phrasing currently used there.
  const content = language === 'bg' ? {
    title: 'Политика за поверителност',
    lastUpdated: 'Последна актуализация: 10 декември 2026 г.',
    sections: [
      {
        title: '1. Въведение',
        text: 'Фактура+ ("ние", "нас", "приложението") се ангажира да защитава поверителността на вашите данни. Тази политика описва какви данни събираме, за какво ги използваме, с кого ги споделяме, колко дълго ги пазим и какви права имате.',
      },
      {
        title: '2. Събирани данни',
        text: 'Събираме следната информация:\n• Имейл адрес и име (при регистрация)\n• Профилна снимка, ако качите такава\n• Данни за фактури и финансови записи, вкл. снимки на фактури и Z-отчети при сканиране и банкови извлечения, ако ги качите\n• Информация за фирмата, вкл. ЕИК и банкови данни, ако ги въведете\n• Данни за служители, въведени от титуляря/мениджъра: имена, заплати, ваучери, осигуровки, отпуски, работен график и работа на празници, както и ведомост от счетоводителя, ако я внесете като PDF (вижте т. 5)\n• Бележки за членове на екипа, въведени от титуляря/мениджъра в профила на служителя\n• Данни за клиенти, ако водите клиенти и вземания: име, телефон, имейл, бележки\n• Лични финансови записи в „Лично тефтерче“ и личните ви вложения във фирмата, ако използвате тези функции - водят се отделно от фирмените данни\n• Личните ви финанси в „Моите пари“, ако ги водите: доход, разходи, пликове, цели и годишни разходи - само ваши (вижте т. 9)\n• Съдържание на екипния календар и вътрешните съобщения, ако използвате тези функции\n• Въпросите, които задавате на AI асистента „Питай за числата си“\n• Мястото на фирмата за прогнозата за времето: градът от адреса ѝ или, ако разрешите, местоположението на устройството, закръглено до около 1 км\n• Историята на AI кредитите: изразходвани, купени и дадени от нас, с причината\n• Ако участвате в пилота: кода за покана, с който сте влезли, канала, от който идва кодът, и отговора ви на въпроса от 6-ата седмица заедно с бележката, ако напишете такава\n• Токен за push известия, ако разрешите известия на устройството\n• Данни за използване на приложението, вкл. за всяко AI действие: коя функция, кога и колко текст е обработен (за отчитане на разхода) - без самото съдържание',
      },
      {
        title: '3. Използване на данните',
        text: 'Използваме вашите данни за:\n• Предоставяне на услугите на приложението\n• Изчисляване на ДДС, ведомости и финансови отчети\n• Координация в екипа (работен график, споделен календар, вътрешни съобщения, push известия)\n• AI функциите: разпознаване на сканирани фактури и Z-отчети, внос на ведомост, отговори на въпроси за финансите ви, съвет за инвестициите, подреждане на артикулите и линията на деня (вижте т. 5)\n• Отчитане на AI кредитите и управление на разхода за AI\n• Оценка на пилота: кои канали водят фирми, които работят с програмата и продължават след него\n• Обработка на плащания при закупуване на AI кредити или план\n• Подобряване на функционалността\n• Изпращане на важни известия',
      },
      {
        title: '4. Съхранение и сигурност',
        text: 'Прилагаме разумни технически и организационни мерки за сигурност: хеширане на пароли, втора стъпка при вход и контрол на достъпа - само членове на вашата фирма с подходяща роля виждат данните ѝ, а всяко създаване, редактиране или изтриване на чувствителни записи (служители, работен график, плащания) се записва в дневник за одит (Audit log), видим за титуляря.\n\nСървърите на програмата се поддържат от Render, а базата данни - от MongoDB. Когато е включено файлово хранилище (Cloudflare R2, в Европейския съюз), там се пазят снимките на документите и дневното резервно копие на данните на всяка фирма. Месечното копие по имейл се заключва с парола, която задавате вие.',
      },
      {
        title: '5. AI обработка на данни',
        text: 'За AI функциите използваме Anthropic (доставчик на модела Claude, със седалище в САЩ). За всяко действие изпращаме само нужното за него:\n• Сканиране на фактура или Z-отчет: снимката на документа.\n• Въпрос към асистента: въпроса, обобщение на числата на фирмата, които имате право да виждате, и - когато асистентът трябва да потърси - конкретни справки от данните на фирмата (артикули, доставчици, клиенти, периоди), отново само в рамките на правата ви.\n• Внос на ведомост: PDF файла. Той може да съдържа ЕГН - програмата ги показва само за сверка и не ги запазва; запазват се само имената, длъжностите и сумите, които потвърдите.\n• Съвет за инвестициите: обобщение на личните вложения, печалбата и какво я е движило през месеца.\n• Подреждане на артикулите: само имената на купените артикули, без цени и доставчици.\n• Линията на деня: само датата, сезона, времето и празниците - без данни на фирмата.\n\nAnthropic обработва тези данни само за да върне резултата в приложението, според условията си за търговски достъп, които не позволяват данните да се използват за обучение на моделите. Предаването към САЩ става при стандартните договорни клаузи на ЕС.\n\nВсяко AI действие, което пуснете сами, струва 1 AI кредит; подреждането на артикулите и линията на деня са безплатни. AI функциите са по избор - всичко останало работи и без тях. По време на пилота собственикът на програмата може временно да спре AI за пилотните фирми; тогава данните им не се изпращат към Anthropic.',
      },
      {
        title: '6. Други доставчици',
        text: 'За да работи програмата, използваме и:\n• Stripe - за плащанията (вижте т. 7)\n• Resend - за имейлите: кодове за потвърждение и за вход, нулиране на парола, месечното копие\n• MET Norway (прогноза за времето) и OpenStreetMap (намиране на мястото по града) - получават само града или закръглените координати, без други данни за фирмата\n• Услугата за push известия на браузъра или телефона ви (Google, Apple или Mozilla) - получава само текста на известието\n\nВсеки от тях получава само каквото е нужно за конкретната задача.',
      },
      {
        title: '7. Плащания',
        text: 'При закупуване на AI кредити или план плащането се обработва директно от Stripe - сертифициран международен доставчик на платежни услуги. НЕ съхраняваме номера на банкови карти - те се въвеждат директно в сигурната платежна страница на Stripe. До нас достига само резултатът от плащането и минималната информация за транзакцията, необходима за счетоводни цели.',
      },
      {
        title: '8. Споделяне на данни',
        text: 'Данните на фирмата (фактури, оборот, служители и т.н.) се виждат от членовете на вашата фирма според ролята и правата им - това не е споделяне с трета страна, а вътрешен достъп в рамките на екипа, който сами управлявате.\n\nСобственикът на програмата има служебен пулт, в който вижда само как се ползва програмата: името на фирмата, името и имейла на собственика ѝ, броя на хората в нея, последната активност, броя въведени документи, изразходваните AI кредити и разхода за AI, а за пилотните фирми - канала и отговора от 6-ата седмица. В пулта не се виждат фактури, суми, заплати, клиенти или служители. Технически достъп до самата база има само поддръжката на програмата и го използва само при нужда, например при проблем, за който сте писали.\n\nНЕ продаваме и НЕ споделяме вашите лични данни с външни трети страни, освен:\n• Когато е необходимо за предоставяне на услугата (вижте т. 4, 5, 6 и 7)\n• По закон или съдебно разпореждане\n• С ваше изрично съгласие',
      },
      {
        title: '9. „Моите пари“ – личното ви пространство',
        text: '„Моите пари“ е само ваше пространство за личните ви финанси.\n• Данните се пазят към вашия акаунт, а не към фирмата, и са криптирани в базата.\n• Никой от фирмата не ги вижда - нито собственикът, нито мениджърът, нито счетоводителят. Не влизат в копията, експортите и дневника за одит на фирмата, не се изпращат към AI и не се показват в служебния пулт на програмата. Не се вижда дори дали ги ползвате.\n• Числата от работата - денят на заплатата, вашите смени и отпуски, а ако собственикът разреши - и заплатата и ваучерите ви по ведомостта - се показват само на вас и само в „Моите пари“. Нищо оттам не се връща към фирмата.\n• Можете да сложите ПИН, да изтеглите всичко и да го изтриете наведнъж. Ако напуснете фирмата, данните остават при вас; изтриете ли акаунта си, се изтриват и те.\n• Уроците там са с образователна цел и не са финансов или инвестиционен съвет.',
      },
      {
        title: '10. Колко дълго пазим данните',
        text: '• Данните на фирмата се пазят, докато акаунтът ѝ съществува.\n• Ако след пробния период или пилота фирмата няма активен план, акаунтът минава в режим „само за четене“: всичко се вижда и може да се изтегли, но не се въвеждат нови данни и няма AI. Изтриваме данните едва след 24 месеца без вход и след предупреждение по имейл.\n• Законът задължава фирмата да пази счетоводните си документи - пазете копие (Excel, PDF или пълно копие от екрана „Копие на данните“).\n• Данните от пилота (код, канал, отговор) се пазят, докато фирмата е в програмата.',
      },
      {
        title: '11. Вашите права',
        text: 'Имате право да:\n• Достъпите вашите данни\n• Коригирате неточности\n• Изтриете акаунта си (Профил → Акаунт и сигурност → Изтрий акаунта) - премахва трайно личните ви данни (име, имейл, парола, снимка). Фирмените записи (фактури, служители и т.н.) остават достъпни за останалите членове на фирмата, а ако сте били неин единствен собственик - се запазват по счетоводното законодателство, без връзка към ваш личен акаунт\n• Експортирате данните си (Excel/PDF от съответните екрани), а тези в „Моите пари“ - да ги изтеглите или изтриете оттам по всяко време\n• Оттеглите съгласието си\n• Подадете жалба до Комисията за защита на личните данни',
      },
      {
        title: '12. Контакт',
        text: 'За въпроси относно поверителността, моля свържете се с титуляря на вашата фирма или системния администратор в приложението.',
      },
    ],
  } : {
    title: 'Privacy Policy',
    lastUpdated: 'Last updated: December 10, 2026',
    sections: [
      {
        title: '1. Introduction',
        text: 'Fakturaplus ("we", "us", "the app") is committed to protecting the privacy of your data. This policy describes what data we collect, what we use it for, whom we share it with, how long we keep it, and what rights you have.',
      },
      {
        title: '2. Data Collection',
        text: 'We collect the following information:\n• Email address and name (during registration)\n• A profile photo, if you upload one\n• Invoice and financial record data, incl. photos of invoices and Z reports taken while scanning, and bank statements if you upload them\n• Company information, incl. tax ID (EIK) and bank details if you enter them\n• Employee data entered by the owner/manager: names, salaries, vouchers, insurance, leave, work schedule, and holiday work, as well as a payroll sheet from your accountant if you import it as a PDF (see section 5)\n• Notes about team members, entered by the owner/manager on an employee\'s profile\n• Customer data, if you track customers and receivables: name, phone, email, notes\n• Personal financial entries in the "Wallet" (personal ledger) and your personal investments in the company, if you use these features - kept separate from company data\n• Your own finances in My money, if you keep them: income, spending, envelopes, goals and yearly costs - yours alone (see section 9)\n• Team calendar and internal message content, if you use those features\n• Questions you ask the "Ask about your numbers" AI assistant\n• The company\'s place for the weather forecast: the city from its address or, if you allow it, the device\'s location rounded to about 1 km\n• The history of AI credits: spent, bought, and given by us, with the reason\n• If you take part in the pilot: the invitation code you joined with, the channel the code came from, and your answer to the sixth-week question together with your note, if you write one\n• A push notification token, if you allow notifications on your device\n• App usage data, incl. for each AI action: which feature, when, and how much text was processed (to account for the cost) - without the content itself',
      },
      {
        title: '3. Data Usage',
        text: 'We use your data to:\n• Provide app services\n• Calculate VAT, payroll, and financial reports\n• Support team coordination (work schedule, shared calendar, internal messages, push notifications)\n• Run the AI features: recognizing scanned invoices and Z reports, importing payroll, answering questions about your finances, investment advice, grouping items, and the line of the day (see section 5)\n• Account for AI credits and manage the cost of AI\n• Evaluate the pilot: which channels bring companies that work with the program and continue after it\n• Process payments when you buy AI credits or a plan\n• Improve functionality\n• Send important notifications',
      },
      {
        title: '4. Storage and Security',
        text: "We apply reasonable technical and organizational security measures: password hashing, a second step at sign-in, and access control - only members of your company with the appropriate role can see its data, and creating, editing, or deleting sensitive records (employees, work schedule, payments) is recorded in an audit log visible to the owner.\n\nThe program's servers are run by Render and its database by MongoDB. When file storage is switched on (Cloudflare R2, in the European Union), it holds the photos of documents and the daily backup of each company's data. The monthly backup by email is locked with a password you set.",
      },
      {
        title: '5. AI Processing',
        text: 'For the AI features we use Anthropic (provider of the Claude model, based in the USA). For each action we send only what it needs:\n• Scanning an invoice or a Z report: the photo of the document.\n• A question to the assistant: the question, a summary of the company\'s figures you are allowed to see, and - when the assistant has to look something up - specific look-ups in the company\'s data (items, suppliers, customers, periods), again only within your rights.\n• Payroll import: the PDF file. It may contain personal ID numbers (EGN) - the program shows them only for checking and does not keep them; only the names, positions, and amounts you confirm are kept.\n• Investment advice: a summary of the personal investments, the profit, and what moved it during the month.\n• Grouping items: only the names of the items bought, without prices or suppliers.\n• The line of the day: only the date, the season, the weather, and the holidays - no company data.\n\nAnthropic processes this data only to return the result in the app, under its commercial terms, which do not allow the data to be used to train its models. The transfer to the USA is made under the EU standard contractual clauses.\n\nEvery AI action you start yourself costs 1 AI credit; grouping items and the line of the day are free. The AI features are optional - everything else works without them. During the pilot, the owner of the program may pause AI for the pilot\'s companies for a while; their data is then not sent to Anthropic.',
      },
      {
        title: '6. Other Providers',
        text: "To run the program we also use:\n• Stripe - for payments (see section 7)\n• Resend - for emails: confirmation and sign-in codes, password reset, the monthly backup\n• MET Norway (weather forecast) and OpenStreetMap (finding the place by city) - they receive only the city or the rounded coordinates, no other company data\n• Your browser's or phone's push notification service (Google, Apple, or Mozilla) - it receives only the notification's text\n\nEach of them receives only what the task at hand needs.",
      },
      {
        title: '7. Payments',
        text: "When you buy AI credits or a plan, payment is processed directly by Stripe, a certified international payment service provider. We do NOT store card numbers - they are entered directly on Stripe's secure payment page. We only receive the payment result and the minimal transaction information needed for accounting purposes.",
      },
      {
        title: '8. Data Sharing',
        text: "Your company's data (invoices, revenue, employees, etc.) is visible to members of your company according to their role and permissions - this is internal access within a team you manage, not sharing with a third party.\n\nThe owner of the program has a service panel that shows only how the program is used: the company's name, its owner's name and email, how many people it has, the last activity, the number of documents entered, the AI credits spent and the cost of AI, and for pilot companies - the channel and the sixth-week answer. The panel shows no invoices, amounts, salaries, customers, or employees. Technical access to the database itself is held only by the program's support, and it is used only when needed, for example for a problem you wrote about.\n\nWe do NOT sell or share your personal data with outside third parties, except:\n• When necessary to provide the service (see sections 4, 5, 6, and 7)\n• By law or court order\n• With your explicit consent",
      },
      {
        title: '9. My money - your own space',
        text: "My money is a space for your own finances, yours alone.\n• It is kept with your account, not the company, and sealed (encrypted) in the database.\n• Nobody at the company sees it - not the owner, the manager or the accountant. It is not in the company's copies, exports or audit log, it is never sent to AI, and it does not show in the program's service panel. Not even whether you use it.\n• The numbers from work - your pay day, your shifts and leave and, if the owner allows it, your pay and vouchers from the payroll - are shown to you alone and only in My money. Nothing goes back from it to the company.\n• You can set a PIN, download all of it and delete it at once. If you leave the company, it stays with you; if you delete your account, it goes too.\n• The lessons there are for learning and are not financial or investment advice.",
      },
      {
        title: '10. How Long We Keep Data',
        text: "• A company's data is kept as long as its account exists.\n• If, after the trial period or the pilot, the company has no active plan, the account becomes read-only: everything can be seen and downloaded, but no new data is entered and there is no AI. We delete the data only after 24 months without a sign-in and after a warning by email.\n• The law requires the company to keep its accounting documents - keep a copy (Excel, PDF, or a full copy from the \"Copy of the data\" screen).\n• The pilot's data (code, channel, answer) is kept as long as the company is in the program.",
      },
      {
        title: '11. Your Rights',
        text: "You have the right to:\n• Access your data\n• Correct inaccuracies\n• Delete your account (Profile → Account & Security → Delete account) - permanently removes your personal data (name, email, password, photo). Company records (invoices, employees, etc.) remain available to other company members, or, if you were its sole owner, are retained under accounting law with no link to a personal account\n• Export your data (Excel/PDF from the relevant screens), and download or delete what is in My money from there at any time\n• Withdraw your consent\n• Lodge a complaint with the Commission for Personal Data Protection (Bulgaria)",
      },
      {
        title: '12. Contact',
        text: "For privacy questions, please contact your company's owner or system administrator within the app.",
      },
    ],
  };

  return (
    <ScreenEnter>
    <ImageBackground source={{ uri: BACKGROUND_IMAGE }} style={styles.backgroundImage}>
      <View style={styles.overlay}>
        <AmbientGlow />
        <SafeAreaView style={styles.container} edges={['top']}>
          <View style={styles.header}>
            <TouchableOpacity style={styles.backButton} onPress={() => router.back()}>
              <Ionicons name="arrow-back" size={24} color="white" />
            </TouchableOpacity>
            <Text style={styles.headerTitle}>{content.title}</Text>
            <View style={styles.headerRight} />
          </View>

          <ScrollView style={styles.scrollView} showsVerticalScrollIndicator={false}>
            <Text style={styles.lastUpdated}>{content.lastUpdated}</Text>
            
            {content.sections.map((section, index) => (
              <View key={index} style={styles.section}>
                <Text style={styles.sectionTitle}>{section.title}</Text>
                <Text style={styles.sectionText}>{section.text}</Text>
              </View>
            ))}
            
            <View style={{ height: 40 }} />
          </ScrollView>
        </SafeAreaView>
      </View>
    </ImageBackground>
    </ScreenEnter>
  );
}

const styles = StyleSheet.create({
  backgroundImage: {
    flex: 1,
  },
  overlay: {
    flex: 1,
    backgroundColor: withAlpha(COLORS.background, 0.92),
  },
  container: {
    flex: 1,
  },
  header: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    paddingHorizontal: 16,
    paddingVertical: 12,
    borderBottomWidth: 1,
    borderBottomColor: COLORS.border,
  },
  backButton: {
    padding: 8,
  },
  headerTitle: {
    fontSize: 18,
    fontWeight: '600',
    color: 'white',
  },
  headerRight: {
    width: 40,
  },
  scrollView: {
    flex: 1,
    padding: 20,
  },
  lastUpdated: {
    fontSize: 12,
    color: COLORS.textMuted,
    marginBottom: 24,
  },
  section: {
    marginBottom: 24,
  },
  sectionTitle: {
    fontSize: 16,
    fontWeight: '600',
    color: COLORS.primary,
    marginBottom: 8,
  },
  sectionText: {
    fontSize: 14,
    color: COLORS.textSubtle,
    lineHeight: 22,
  },
});
