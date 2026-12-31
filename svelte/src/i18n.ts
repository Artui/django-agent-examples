/**
 * This app is the gallery's localized one, in German.
 *
 * Two halves, and the point is that they are separate. `BOARD` is this app's own
 * chrome, translated the way any app translates itself. `CHAT` is the component's
 * `UiStrings` — its buttons, its placeholders, the sentence it uses when a tool
 * call is declined — which no host CSS or slot can reach, because they are text
 * the component composes at runtime. It takes them from the `strings` property (or
 * a `data-strings` JSON attribute), merged over its English defaults.
 *
 * Only the keys that appear are overridden, so a partial map is legitimate: the
 * rest stay English rather than becoming blank, which is what a missing key in a
 * component's own catalogue usually costs. That also makes this file safe to leave
 * behind when the component adds a string.
 *
 * Not an i18n framework, deliberately. A real app reaches for its framework's
 * own — `@angular/localize`, `vue-i18n`, `svelte-i18n` — and the only thing that
 * changes is where these values come from. What the gallery has to show is the
 * seam into the shadow DOM, and that seam is one object either way.
 */

import type { UiStrings } from "@artooi/agents-web-components";

/** The board's own visible text. */
export const BOARD = {
  title: "Terminplan",
  week: "Wochenraster",
  day: "Tagesspalte",
  agenda: "Terminliste",
  room: "Raum",
  allRooms: "alle",
  backlog: "Sammlung",
  backlogHint: "Karte hier ablegen, um sie aus der Woche zu nehmen.",
  unscheduled: "ohne Termin",
  assistant: "Terminassistent",
} as const;

/**
 * The component's own strings. Keys are `UiStrings`; anything omitted keeps the
 * English default.
 */
export const CHAT: Partial<UiStrings> = {
  inputPlaceholder: "Frag mich etwas...",
  answerPlaceholder: "Antwort...",
  send: "Senden",
  stop: "Anhalten",
  newChat: "Neues Gespräch",
  chatHistory: "Verlauf",
  checkpoints: "Lauf fortsetzen",
  noCheckpoints: "Noch nichts fortzusetzen.",
  resumeRun: "Fortsetzen",
  forkRun: "Verzweigen",
  forkedRun: "verzweigt",
  justNow: "gerade eben",
  minutesAgo: "vor {n} Min.",
  hoursAgo: "vor {n} Std.",
  daysAgo: "vor {n} Tagen",
  collapse: "Einklappen",
  expand: "Ausklappen",
  confirmRun: "Auf dem Plan verschieben? Die Änderung wird sofort gespeichert.",
  confirm: "Verschieben",
  cancel: "Abbrechen",
  declinedAction: "Vom Benutzer abgelehnt.",
  approvalPrompt: "Diese Aktion ausführen?",
  approve: "Genehmigen",
  deny: "Ablehnen",
  askUserAction: "Frage",
  submit: "Absenden",
  otherOption: "Andere...",
  attachFiles: "Datei anhängen",
  recordVoice: "Sprachaufnahme",
  resizePanel: "Größe ändern",
  details: "Details",
  thinking: "Denkt nach",
  toolRunning: "läuft...",
  // The row a run's consecutive tool calls fold into, which is the component's
  // default display, so it labels every run that calls a tool. `toolStepRepeat`
  // is left out: its "({n})" reads the same in German.
  toolGroupSteps: "{count} Schritte",
  toolGroupWorking: "Arbeitet {count} Schritte ab",
  toolGroupWorked: "{count} Schritte abgearbeitet",
  toolGroupWaiting: "{count} offen",
  toolGroupFailed: "{count} fehlgeschlagen",
  toolGroupDeclined: "{count} abgelehnt",
  // A tool card's arguments and result, drawn as a list with a raw JSON toggle.
  toolPayloadViewRaw: "Rohdaten anzeigen",
  toolPayloadHideRaw: "Rohdaten ausblenden",
  toolPayloadYes: "Ja",
  toolPayloadNo: "Nein",
  toolPayloadEmpty: "Keine",
  toolPayloadEmptyText: "Leerer Text",
  toolPayloadEmptyList: "Leere Liste",
  toolPayloadEmptyObject: "Leeres Objekt",
  toolPayloadItems: "Einträge ({count})",
  toolPayloadFields: "Felder ({count})",
  toolPayloadItemOf: "{index} von {count}",
  // The planner sub-agent's row, on a run that delegates to it.
  subAgentWorking: "Arbeitet...",
  subAgentDelegatedTo: "An {agent} übergeben",
  subAgentFinished: "{agent} ist fertig",
  subAgentUnfinished: "{agent} lief noch, als der Lauf endete",
  subAgentFailed: "Der Unteragent ist fehlgeschlagen",
  subAgentSteps: "Schritte des Unteragenten",
  // Stop on the planner's row, and what came of it.
  subAgentControls: "Steuerung der Aufgabe",
  subAgentStop: "{agent} anhalten",
  subAgentCancelled: "{agent} wurde abgebrochen",
  subAgentControlStopping: "Der Unteragent wird schon angehalten.",
  subAgentControlFinished: "Der Unteragent ist schon fertig.",
  subAgentControlFailed: "Der Unteragent war nicht erreichbar. Versuch es noch einmal.",
  subAgentControlUnavailable: "Diese Aufgabe lässt sich von hier aus nicht steuern.",
  // A delegated task's own conversation: the parent's card from it, and the links between them.
  childReport: "Bericht von {agent}",
  childReportMore: "Mehr anzeigen",
  childReportLess: "Weniger anzeigen",
  childQuestion: "Frage von {agent}",
  childSessionOpen: "Aufgabe von {agent} öffnen",
  childSessionNeedsYou: "Die Aufgabe von {agent} braucht dich",
  parentThread: "Aus {title}",
  parentThreadUnlisted: "Aus dem Gespräch, das dieses begonnen hat",
  connectionLost: "Verbindung verloren.",
  skillNeeds: "„{title}“ braucht {fields} — unten ausfüllen und senden.",
  // The place chip in the composer, which every app gets from its `routeMap`.
  placeShared: "Der Assistent erfährt, dass du auf {label} bist",
  placeWithheld: "{label} wird mit deiner nächsten Nachricht nicht gesendet",
  placeStopSharing: "Diese Seite nicht mehr teilen",
  placeShareAgain: "Diese Seite wieder teilen",
  // The conversation list's date headings.
  threadsToday: "Heute",
  threadsPreviousWeek: "Letzte 7 Tage",
  threadsOlder: "Älter",
  // Only drawn by a placement that can maximise; this app is `embedded`.
  maximize: "Maximieren",
  restore: "Wiederherstellen",
  thoughtFor: "{seconds} s nachgedacht",
  // A failed run, by the code django-ag-ui sends.
  runErrorTimedOut: "Die Antwort hat zu lange gedauert und wurde abgebrochen.",
  runErrorInterrupted: "Die Antwort wurde unterbrochen, bevor sie fertig war.",
  runErrorFailed: "Die Antwort ist fehlgeschlagen. Versuch es gleich noch einmal.",
  runErrorStalled: "Es kommt keine Antwort mehr an.",
  runErrorNewChat: "Neues Gespräch beginnen",
  mcpAppConfirmMessage: "Diese App möchte diese Nachricht für dich senden:",
  mcpAppConfirmTool: "Diese App möchte „{tool}“ ausführen",
  mcpAppUnsupported: "Eine App-Ansicht kann hier nicht gezeigt werden: {uri}",
  mcpAppExitFullscreen: "Vollbild beenden",
  modelFileImage: "Vom Assistenten erstelltes Bild",
  modelFileDownload: "Herunterladen",
  modelFileDownloadLabel: "{name} herunterladen",
  modelFileUploaded: "Eine Datei beim Anbieter des Modells, die hier nicht angezeigt werden kann",
  modelFileRemoved: "Hier war eine Datei, sie wurde entfernt",
  modelFileUnreadable: "Eine Datei vom Assistenten konnte nicht gelesen werden",
  // The token line under a turn, drawn only where `show-usage` is set.
  usageBoth: "{input} ein · {output} aus (Tokens)",
  usageInput: "{input} ein (Tokens)",
  usageOutput: "{output} aus (Tokens)",
  // The conversation list: its panel, search and rows.
  chats: "Gespräche",
  conversation: "Gespräch",
  closeHistory: "Verlauf schließen",
  backToConversation: "Zurück zum Gespräch",
  searchConversations: "Gespräche durchsuchen",
  noConversations: "Noch keine Gespräche.",
  noMatches: "Kein Gespräch passt dazu.",
  weeksAgo: "vor {n} Wo.",
  rename: "Umbenennen",
  renameConversation: "Gespräch umbenennen",
  delete: "Löschen",
  deleteConversation: "Gespräch löschen",
  deletePrompt: "Löschen?",
  create: "Erstellen",
  save: "Speichern",
  remove: "Entfernen",
  undo: "Rückgängig",
  pause: "Pausieren",
  resume: "Fortsetzen",
  turnOn: "Einschalten",
  turnOff: "Ausschalten",
  moreControls: "Mehr",
  expandUnread: "Ausklappen – {count} ungelesen",
  // The transcript and the message actions this app keeps at their default.
  message: "Nachricht",
  messageActions: "Aktionen zur Nachricht",
  copyMessage: "Nachricht kopieren",
  copyCode: "Kopieren",
  copied: "Kopiert",
  copyFailed: "Kopieren fehlgeschlagen",
  retry: "Wiederholen",
  retryMessage: "Noch einmal versuchen",
  quoteSelection: "Zitieren",
  jumpToLatest: "Zum Neuesten springen",
  suggestions: "Vorgeschlagene Anschlussfragen",
  thoughts: "Gedanken",
  navigating: "Navigiert…",
  stopped: "Angehalten",
  enqueuedMessages: "Während des Laufs hinzugefügt",
  queued: "Wartet auf das Senden",
  removeQueued: "„{text}“ nicht senden",
  usingSkill: "Verwendet den Skill {name}",
  readingGuide: "Liest den Leitfaden {name}",
  historyCompacted:
    "Frühere Beiträge wurden gekürzt, damit sie ins Kontextfenster passen ({count} entfernt)",
  historyReplaced:
    "Der Server hat den Verlauf dieses Gesprächs ersetzt. Neu laden, um ihn zu sehen.",
  runInterrupted: "Die letzte Antwort ist nicht fertig geworden – die Seite hat sich vorher geändert.",
  notConnected: "Dieser Chat ist mit keinem Agenten verbunden, die Nachricht wurde nicht gesendet.",
  pageMoved:
    "Die Seite hat sich seit dem letzten Lesen geändert. Rufe read_page auf, um die aktuelle Seite zu sehen, und versuche es dann noch einmal.",
  chartUndrawable: "Aus den gesendeten Daten ließ sich kein Diagramm zeichnen, deshalb wurde es entfernt.",
  chatMinimised: "Dieses Fenster minimiert",
  chatMoved: "Dieses Fenster aus dem Weg geschoben",
  // Screen-reader announcements of a run's progress.
  announceResponding: "Der Assistent antwortet",
  announceAnswerReady: "Der Assistent hat geantwortet",
  announceAwaitingDecision: "Wartet auf deine Genehmigung: {count}",
  announceAwaitingAnswer: "Eine Frage wartet auf deine Antwort",
  announceFailed: "Die Antwort ist fehlgeschlagen",
  announceStopped: "Antwort angehalten",
  // Tool cards. The English statuses lead with a glyph; these say it in words.
  toolDone: "fertig",
  toolError: "Fehler",
  toolDeclined: "abgelehnt",
  toolInterrupted: "nicht fertig",
  toolDeferred: "wartet auf dich",
  argumentsLabel: "Argumente",
  resultLabel: "Ergebnis",
  errorLabel: "Fehler",
  declinedLabel: "Abgelehnt",
  interruptedLabel: "Nicht fertig",
  callNotFinished:
    "Nicht fertig: Der Lauf endete oder ging weiter, bevor dieser Werkzeugaufruf ein Ergebnis lieferte.",
  // Approvals and confirmations, including the reviewer that clears a call.
  approveAction: "Aktion genehmigen",
  confirmAction: "Aktion bestätigen",
  confirmAlways: "Immer erlauben",
  confirmCheckFailed:
    "Nicht ausgeführt: Die Prüfung, ob diese Aktion eine Bestätigung braucht, ist fehlgeschlagen.",
  approvalEditArgs: "Argumente vor dem Genehmigen bearbeiten",
  approvalArgsInvalid: "Das ist kein gültiges JSON, daher wurde nichts gesendet.",
  approvalArgsNotAnObject: "Die Argumente müssen ein JSON-Objekt sein.",
  approvalEditFields: "Bearbeiten",
  approvalEditJson: "Als JSON bearbeiten",
  approvalFieldInvalid: "{field} braucht einen gültigen Wert, daher wurde nichts gesendet.",
  decisionApproved: "von dir genehmigt",
  decisionDeclined: "von dir abgelehnt",
  answeredByReviewer: "Von einem Prüfmodell genehmigt",
  // A routine's firing: the card of a call it ran unasked, and its thread in the list.
  answeredByRoutine: "Von einer Routine genehmigt",
  routineBadge: "Von der Routine {name} ausgeführt",
  // A folded group's count of calls the reviewer cleared, and the model and sources of an answer.
  toolGroupPreApproved: "{count} vorab genehmigt",
  answeredByModel: "Beantwortet von {model}",
  citations: "Quellen ({count})",
  citationDocument: "Dokument",
  // Checkpoints: why a run cannot be continued yet.
  continueNeedsTurn:
    "Schreib zuerst den nächsten Beitrag ins Eingabefeld und wähle dann einen Lauf zum Fortsetzen.",
  continueWhileLoading:
    "Warte, bis das Gespräch geladen ist, und wähle dann einen Lauf zum Fortsetzen.",
  continueWhileRunning:
    "Warte auf die aktuelle Antwort oder halte sie an und wähle dann einen Lauf zum Fortsetzen.",
  resumeUnavailable:
    "Dieser Lauf lässt sich nicht mehr fortsetzen. Verzweige ihn, um von dort in einem neuen Gespräch weiterzumachen.",
  conversationNotLoaded:
    "Das Gespräch konnte nicht vom Server geladen werden, deshalb wurde nichts gesendet. Versuch es noch einmal.",
  // Mentions: the note in the menu when a search fails.
  mentionsFailed: "Die Suche ist fehlgeschlagen. Tippe weiter, um es noch einmal zu versuchen.",
  // Attachments and voice.
  removeAttachment: "Anhang entfernen",
  retryUpload: "Hochladen wiederholen",
  uploadFailed: "Hochladen fehlgeschlagen",
  attachmentsStillUploading:
    "{n} Datei wird noch hochgeladen – sie wurde nicht mit dieser Nachricht gesendet und bleibt angehängt.",
  fileTypeNotAllowed: "Dateityp nicht erlaubt",
  tooLarge: "Zu groß (max. {size})",
  stopRecording: "Aufnahme beenden",
  transcribing: "Wird transkribiert…",
  transcriptionFailed: "Transkription fehlgeschlagen",
  recordingLimit: "Nach {n} Minuten angehalten – das Aufgenommene wird transkribiert.",
  // The skill editor, which the board mount serves.
  skills: "Skills",
  manageSkills: "Skills verwalten",
  newSkill: "Neuer Skill",
  newSkillTitle: "Neuer Skill",
  editSkillTitle: "Skill bearbeiten",
  noSkills: "Noch keine Skills",
  noSkillsBody:
    "Ein Skill ist eine Anleitung, die du oder der Agent beim Namen aufrufen kann, etwa {example}.",
  draftSkill: "Mit dem Agenten entwerfen",
  writeSkill: "Selbst schreiben",
  skillName: "Name",
  skillNameHint: "Kleinbuchstaben, Wörter mit Bindestrich verbunden. Das tippst du nach /.",
  skillDescription: "Beschreibung",
  skillDescriptionHint:
    "Bis er den Skill lädt, liest der Agent nur diese Zeile, also sag, wann er passt.",
  skillBody: "Anleitung",
  skillBodyHint: "Markdown. Ein Skill gewährt keine Werkzeuge: Freigaben gelten weiter.",
  skillReach: "Wer ihn nutzen kann",
  skillInMenu: "Im /-Menü",
  skillInMenuHint: "Du wählst ihn in der Palette.",
  skillAgentMayLoad: "Der Agent darf ihn selbst laden",
  skillAgentMayLoadHint: "Wenn die Beschreibung zur Anfrage passt.",
  skillUnreachable:
    "Sind beide aus, erreicht niemand diesen Skill. Schalte ihn lieber aus, wenn das gemeint ist.",
  skillOff: "Aus",
  skillSaved: "/{name} gespeichert",
  skillTurnedOn: "/{name} ist wieder an",
  skillTurnedOff: "/{name} ist aus",
  skillsUnavailable: "Die Skills konnten nicht geladen werden.",
  skillSaveFailed: "Der Skill konnte nicht gespeichert werden.",
  // Whose skill a row is: this policy answers `personal` or `shared`.
  "skillScope:personal": "Persönlich",
  "skillScope:shared": "Firma",
  // Sharing a skill from the editor, and taking it back.
  skillShare: "Teilen",
  skillSharePrompt: "/{name} teilen?",
  skillShareWho:
    "Alle, die hier die geteilten Skills sehen, können ihn nutzen und sich vom Agenten die Anleitung des Skills wiedergeben lassen.",
  skillShareCheck: "Prüf die Anleitung vorher auf private Details.",
  skillShareAgent: "Der Agent darf ihn dann für jede dieser Personen auch selbst laden.",
  skillSharing: "Wird geteilt…",
  skillShared: "/{name} ist geteilt",
  skillShareFailed: "Der Skill konnte nicht geteilt werden.",
  skillUnshare: "Nicht mehr teilen",
  skillUnsharePrompt: "/{name} nicht mehr teilen?",
  skillUnshareWho:
    "Alle anderen verlieren ihn, und er geht an die Person zurück, die ihn erstellt hat. Wenn du das nicht bist, verschwindet er aus deiner Liste.",
  skillUnsharing: "Wird zurückgenommen…",
  skillUnshared: "/{name} ist nicht mehr geteilt",
  skillUnshareFailed: "Der Skill konnte nicht zurückgenommen werden.",
  skillMoveUnsaved:
    "Speichere zuerst deine Änderungen. Das gilt für den Skill, wie er gespeichert ist.",
  // Connectors: the panel the board mount serves, and the lines a connector's
  // tool call and approval card carry.
  connectorProvenance: "Von {name} ({host}), dein Connector",
  connectorProvenanceShared: "Von {name} ({host}), ein geteilter Connector",
  approvalSharedAsks: "Jeder Aufruf eines geteilten Connectors fragt dich zuerst.",
  approvalToolAsks: "Jeder Aufruf dieses Werkzeugs fragt dich zuerst.",
  approvalAlwaysAllow: "{tool} immer erlauben",
  approvalAlwaysAllowFailed:
    "„{tool} immer erlauben“ wurde nicht gespeichert, also wird beim nächsten Mal wieder gefragt.",
  connectorViewWithheld: "Die App-Ansicht dieses Connectors wird hier nicht gezeigt.",
  connectorViewProvenance: "Ansicht von {name} ({host}), dein Connector",
  connectorViewProvenanceShared: "Ansicht von {name} ({host}), ein geteilter Connector",
  connectorViewRefusedDomains:
    "Diese Ansicht wollte sich mit {domains} verbinden; das ist hier nicht erlaubt.",
  connectorViewSignIn: "Verbinde {name}, um diese Ansicht zu sehen.",
  // The row under a run that left a connector out because the viewer has not connected it.
  connectorNeedsConnect:
    "{name} ({host}) ist nicht verbunden, daher fehlen seine Werkzeuge in dieser Antwort.",
  connectorNeedsEditor: "Bitte jemanden mit Bearbeitungsrecht, {name} zu verbinden.",
  connectorViewConfirmLink: "{name} ({host}) möchte eine Seite auf {linkHost} öffnen:",
  connectorViewConfirmTool: "{name} ({host}) möchte {tool} ausführen mit:",
  connectors: "Connectors",
  connectorAdd: "Connector hinzufügen",
  connectorNone: "Noch keine Connectors",
  connectorNoneBody:
    "Verbinde einen entfernten MCP-Server, etwa dein Ticketsystem oder ein Team-Wiki, und wähle, welche seiner Werkzeuge der Agent nutzen darf.",
  connectorsUnavailable: "Die Connectors konnten nicht geladen werden.",
  connectorConnected: "Verbunden · {on} von {count} Werkzeugen an",
  connectorNeedsAuth: "Anmeldung nötig",
  connectorChanged: "Werkzeuge geändert",
  connectorRefused: "Von der URL-Richtlinie abgelehnt",
  connectorUnreachable: "Nicht erreichbar",
  connectorOff: "Aus",
  connectorConnect: "Verbinden",
  connectorReview: "Prüfen",
  connectorViewChanged: "Ansicht geändert",
  connectorSignInAgain: "Erneut anmelden",
  connectorSignInAgainBody: "Melde dich erneut bei {name} an, um seine Werkzeuge zu wählen.",
  connectorToolViewChanged: "Ansicht geändert",
  connectorViewChangedNotice:
    "Dieser Server zeigt für einige Werkzeuge eine neue App-Ansicht. Sie funktionieren weiter; ihre Ansichten bleiben verborgen, bis du sie freigibst.",
  connectorTurnOn: "Einschalten",
  connectorTurnOff: "Ausschalten",
  connectorRemove: "Entfernen",
  connectorTestAgain: "Erneut testen",
  connectorTesting: "Der Server wird nach seinen Werkzeugen gefragt …",
  connectorStartFrom: "Beginnen mit",
  connectorCustom: "Eigener Server",
  connectorPresetHint: "Vorlagen sind die Server, die diese App vorschlägt.",
  connectorName: "Name",
  connectorNameHint: "So nennen ihn der Agent und die Freigabekarten.",
  connectorUrl: "Server-URL",
  connectorUrlHint: "Ein entfernter MCP-Server, über https.",
  connectorUrlPlaceholder: "https://example.com/mcp",
  connectorUrlLocked: "Von der Vorlage vorgegeben.",
  connectorToken: "API-Token",
  connectorTokenHint: "Der Server der App bewahrt ihn auf und zeigt ihn nie wieder.",
  connectorAddNotice:
    "Seine Werkzeuge sind aus, bis du sie wählst, und jeder Aufruf fragt dich zuerst.",
  connectorCancel: "Abbrechen",
  connectorSaveConnect: "Speichern und verbinden",
  connectorSaveTest: "Speichern und testen",
  connectorRequired: "Pflichtfeld.",
  connectorSaveFailed: "Speichern fehlgeschlagen. Versuch es noch einmal.",
  connectorConnectTitle: "{name} verbinden",
  connectorWaiting: "Warten auf {name}",
  connectorWaitingBody:
    "Melde dich im geöffneten Fenster an und erlaube den Zugriff. Dieses Feld macht danach von selbst weiter.",
  connectorOpenAgain: "Erneut öffnen",
  connectorBlocked:
    "Das Anmeldefenster ging nicht auf. Erlaube Pop-ups für diese Seite und öffne es erneut.",
  connectorNotConnected: "{name} wurde nicht verbunden. Öffne es erneut oder brich ab.",
  connectorNeedsAuthBody: "Melde dich bei {name} an, um seine Werkzeuge zu wählen.",
  connectorUnreachableBody: "Der Server hat seine Werkzeuge nicht genannt. Teste später erneut.",
  connectorToolsOn: "{on} von {count} an",
  connectorTurnAllOn: "Alle einschalten",
  connectorNoTools: "Der Server bietet keine Werkzeuge an.",
  connectorToolInRun: "{name} im Lauf",
  connectorAppTools: "Von der Ansicht dieses Connectors genutzt",
  connectorAppToolsNotice:
    "Nur seine Ansicht ruft diese auf, nie das Modell. Die Ansicht fragt dich vor jedem Aufruf.",
  connectorToolForView: "{name} für die Ansicht",
  connectorOnEachCall: "Bei jedem Aufruf",
  connectorAsk: "Fragen",
  connectorAlwaysAllow: "Immer erlauben",
  connectorAsksEveryTime: "Fragt jedes Mal",
  connectorAskNotice:
    "Jeder Aufruf fragt dich zuerst. „Immer erlauben“ überspringt die Frage nur für dieses Werkzeug.",
  connectorAlwaysForbidden:
    "Jeder Aufruf eines Connector-Werkzeugs fragt dich zuerst: „Immer erlauben“ ist hier abgeschaltet.",
  connectorAlwaysSomeForbidden:
    "Jeder Aufruf fragt dich zuerst. „Immer erlauben“ überspringt die Frage nur für dieses Werkzeug und ist hier für einige dieser Werkzeuge abgeschaltet.",
  connectorCannotBeUsed: "Nicht nutzbar",
  connectorChangedNotice:
    "Die Werkzeuge des Servers sind nicht die, die du freigegeben hast. Die unveränderten laufen weiter, die übrigen bleiben außen vor, bis du sie freigibst.",
  connectorToolNew: "Neu",
  connectorToolChanged: "Geändert",
  connectorToolRemoved: "Entfernt",
  connectorToolRemovedBody: "Vom Server nicht mehr angeboten.",
  connectorSave: "Speichern",
  connectorApproveChanges: "Änderungen freigeben",
  connectorSaved: "{name} gespeichert",
  connectorSignedIn: "Bei {name} angemeldet; wähle seine Werkzeuge",
  connectorIsOff: "{name} ist aus; Anmeldung und Werkzeuge bleiben erhalten",
  connectorRemoved: "{name} entfernt und abgemeldet",
  connectorRemovePrompt: "{name} entfernen?",
  connectorRemoveBody: "Seine Anmeldung und Werkzeugauswahl werden mitgelöscht.",
  connectorRemoveSharedPrompt: "{name} für alle entfernen?",
  connectorRemoveSharedBody:
    "Alle verlieren den Connector, und seine Anmeldung und Werkzeugauswahl werden mitgelöscht.",
  connectorOn: "An",
  connectorMemberConnected: "Verbunden",
  connectorSignOut: "Abmelden",
  connectorSignOutPrompt: "Alle von {name} abmelden?",
  connectorSignOutShared:
    "Die Verbindung fehlt dann allen, bis jemand mit Bearbeitungsrecht sie neu herstellt.",
  connectorTeamConnected: "Für das Team verbunden",
  connectorTeamNotConnected: "Nicht verbunden: frag eine Bearbeiterin oder einen Bearbeiter",
  connectorReadOnlyNotice:
    "Wer ihn bearbeitet, wählt die Werkzeuge, die der Agent nutzen darf, und jeder Aufruf fragt dich zuerst.",
  connectorReadOnlyNoTools: "Noch sind keine Werkzeuge eingeschaltet.",
  connectorReadOnlyTools: "Werkzeuge",
  connectorShared: "Eine Anmeldung für alle",
  connectorSharedHint:
    "Alle nutzen die Anmeldung, die du verbindest, statt ihrer eigenen. Nur wer ihn bearbeitet, kann sie verbinden.",
  connectorSignedOut: "Von {name} abgemeldet",
  connectorMemberSignedIn: "Bei {name} angemeldet",
};
