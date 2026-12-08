import SwiftUI

@main
struct PuntoCeroApp: App {
    @State private var targetURL: URL = WebContainerView.defaultURL

    var body: some Scene {
        WindowGroup {
            ContentView(targetURL: $targetURL)
                .preferredColorScheme(.light)
                .onOpenURL { incomingURL in
                    if incomingURL.host == WebContainerView.allowedHost {
                        targetURL = incomingURL
                    }
                }
        }
    }
}

struct ContentView: View {
    @Binding var targetURL: URL
    @State private var isLoading = true
    @State private var loadError: String?

    var body: some View {
        ZStack {
            Color("BrandBackground")
                .ignoresSafeArea()

            WebContainerView(
                url: targetURL,
                isLoading: $isLoading,
                loadError: $loadError
            )
            .ignoresSafeArea(edges: .bottom)

            if isLoading {
                VStack(spacing: 16) {
                    Circle()
                        .fill(Color(red: 213 / 255, green: 244 / 255, blue: 130 / 255))
                        .frame(width: 68, height: 68)
                    ProgressView()
                        .tint(Color(red: 213 / 255, green: 244 / 255, blue: 130 / 255))
                }
                .frame(maxWidth: .infinity, maxHeight: .infinity)
                .background(Color("BrandBackground").ignoresSafeArea())
                .transition(.opacity)
            }

            if let errorMessage = loadError {
                VStack(spacing: 14) {
                    Text("Sin conexión con PuntoCero")
                        .font(.title3.bold())
                        .foregroundColor(.white)
                    Text(errorMessage)
                        .font(.subheadline)
                        .foregroundColor(.white.opacity(0.85))
                        .multilineTextAlignment(.center)
                        .padding(.horizontal, 28)
                    Button("Reintentar") {
                        loadError = nil
                        targetURL = WebContainerView.defaultURL
                    }
                    .buttonStyle(.borderedProminent)
                    .tint(Color(red: 213 / 255, green: 244 / 255, blue: 130 / 255))
                    .foregroundColor(Color(red: 18 / 255, green: 43 / 255, blue: 36 / 255))
                }
                .frame(maxWidth: .infinity, maxHeight: .infinity)
                .background(Color("BrandBackground").ignoresSafeArea())
            }
        }
        .statusBarHidden(false)
    }
}
